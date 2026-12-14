#!/usr/bin/env bash
# Проверка серверного контура запуском (GitHub CI, задание containers). НЕ развёртывание:
# одноразовые вымышленные секреты, самоподписанный сертификат, вымышленная компания; всё удаляется.
# Шаги печатают строки CHECK_OK/CHECK_FAILED; любой отказ — ненулевой код возврата.
set -euo pipefail
cd "$(dirname "$0")/.."
C=(docker compose -p itfin -f docker-compose.prod.yml -f docker-compose.ci.yml)
ok() { echo "CHECK_OK $*"; }
fail() { echo "CHECK_FAILED $*"; "${C[@]}" ps -a || true; "${C[@]}" logs --no-color --tail 80 || true; exit 1; }
rnd() { openssl rand -hex 24; }

# 1. Одноразовые секреты и сертификат (в Git не попадают: .gitignore).
PG_PW=$(rnd); APP_PW=$(rnd)
MFA_KEY=$(python3 -c 'import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())')
cat > .env.prod.owner <<ENV
POSTGRES_PASSWORD=$PG_PW
DB_PASSWORD=$PG_PW
DB_USER=fin_owner
FIN_APP_PASSWORD=$APP_PW
ENV
cat > .env.prod <<ENV
DB_APP_PASSWORD=$APP_PW
FIN_ENV=production
DB_NAME=fin_production
DJANGO_SECRET_KEY=$(rnd)
MFA_ENCRYPTION_KEY=$MFA_KEY
DJANGO_ALLOWED_HOSTS=localhost,backend,127.0.0.1
PLATFORM_URL=https://localhost
MINIO_ROOT_USER=ci
MINIO_ROOT_PASSWORD=$(rnd)
ENV
chmod 600 .env.prod .env.prod.owner
mkdir -p ci-tls ci-backups
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=localhost \
  -keyout ci-tls/privkey.pem -out ci-tls/fullchain.pem 2>/dev/null
chmod 644 ci-tls/*.pem
export TLS_CERT_DIR="$PWD/ci-tls" BACKUP_HOST_DIR="$PWD/ci-backups"

# 2. Сборка образов (в реестр ничего не публикуется).
"${C[@]}" build --pull >/dev/null || fail "build"
ok "build backend+frontend"

wait_healthy() {  # имя сервиса, секунд
  local cid; cid=$("${C[@]}" ps -q "$1")
  for _ in $(seq 1 "$2"); do
    [[ "$(docker inspect -f '{{.State.Health.Status}}' "$cid" 2>/dev/null)" == healthy ]] && return 0
    sleep 1
  done
  return 1
}
wait_url() {  # url, секунд
  for _ in $(seq 1 "$2"); do curl -skf -o /dev/null "$1" && return 0; sleep 1; done
  return 1
}
start_and_check() {
  "${C[@]}" up -d || fail "up"
  for s in postgres redis backend; do wait_healthy "$s" 240 || fail "healthy $s"; done
  ok "healthy postgres redis backend"
  [[ "$(docker inspect -f '{{.State.ExitCode}}' "$("${C[@]}" ps -aq migrate)")" == 0 ]] || fail "migrate exit"
  out=$("${C[@]}" logs backend); grep -q DB_SECURITY_OK <<<"$out" || fail "check_db_security"
  ok "migrate + check_db_security при старте backend (DB_SECURITY_OK)"
  wait_url https://localhost/healthz 120 || fail "nginx→backend /healthz"
  [[ "$(curl -sk https://localhost/healthz)" == '{"status": "ok"}' || "$(curl -sk https://localhost/healthz)" == '{"status":"ok"}' ]] \
    || fail "healthz body"
  ok "https /healthz через nginx"
  wait_url https://localhost/ 180 || fail "nginx→frontend /"
  ok "https / через nginx (frontend)"
}

# 3. Первый запуск.
start_and_check

# 4. HTTPS-политика nginx.
code=$(curl -s -o /dev/null -w '%{http_code}' http://localhost/healthz); [[ "$code" == 301 ]] || fail "http→https ($code)"
out=$(curl -skI https://localhost/healthz); grep -qi '^strict-transport-security:' <<<"$out" || fail "HSTS"
code=$(curl -sk -o /dev/null -w '%{http_code}' https://localhost/api/schema/); [[ "$code" == 404 ]] || fail "schema hidden ($code)"
code=$(curl -sk -o /dev/null -w '%{http_code}' https://localhost/admin/); [[ "$code" == 404 ]] || fail "admin hidden ($code)"
code=$(curl -sk -o /dev/null -w '%{http_code}' https://localhost/api/v1/auth/me); [[ "$code" =~ ^40[13]$ ]] || fail "api anon ($code)"
ok "http→https 301, HSTS, /api/schema и /admin закрыты, анонимный API отказан"
code=$(head -c 23000000 /dev/zero | curl -sk -o /dev/null -w '%{http_code}' -X POST --data-binary @- \
       -H 'Content-Type: application/octet-stream' https://localhost/api/v1/files)
[[ "$code" == 413 ]] || fail "nginx предел размера тела ($code)"
ok "nginx: тело больше 21 МБ отклонено (413) до backend"

# 5. Роль приложения в работающей БД.
q() { "${C[@]}" exec -T postgres psql -U fin_owner -d fin_production -tAc "$1"; }
[[ "$(q "select rolsuper::text||rolbypassrls::text from pg_roles where rolname='fin_app'")" == falsefalse ]] || fail "fin_app attrs"
ok "fin_app: NOSUPERUSER NOBYPASSRLS"
out=$("${C[@]}" exec -T backend python manage.py check_db_security); grep -q DB_SECURITY_OK <<<"$out" \
  || fail "check_db_security backend"
ok "backend соединён ролью без обхода RLS"
out=$("${C[@]}" exec -T backend env); grep -qF "$PG_PW" <<<"$out" && fail "пароль владельца в окружении backend"
grep -qE '^(DB_PASSWORD|POSTGRES_PASSWORD)=' <<<"$out" && fail "переменная пароля владельца в backend"
ok "R-93: у backend нет пароля владельца БД"
[[ "$(q "select current_setting('fin.env', true)")" == production ]] || fail "метка fin.env"
ok "FIN_ENV=production, база fin_production помечена fin.env=production"

# 6. Очереди: worker отвечает, beat запущен.
# Вывод сохраняется в переменную: при `set -o pipefail` конструкция `cmd | grep -q` даёт ложный отказ
# (grep закрывает канал раньше, cmd получает SIGPIPE) — так падал прогон 49015276573.
pong=""
for _ in $(seq 1 60); do
  pong=$("${C[@]}" exec -T worker celery -A config inspect ping --timeout 5 2>&1 || true)
  grep -q pong <<<"$pong" && break; sleep 2
done
echo "$pong"
grep -q pong <<<"$pong" || fail "celery worker ping"
out=$("${C[@]}" logs beat); grep -qi "beat: Starting" <<<"$out" || fail "celery beat"
ok "celery worker pong, beat запущен"

# 7. Вымышленная компания; вывод (временный пароль) в журнал CI не печатается.
"${C[@]}" run --rm -T migrate \
  python manage.py bootstrap_company --name "Учебная компания CI" --ceo-email ceo@example.invalid >/dev/null \
  || fail "bootstrap_company"
before=$(q "select count(*) from core_company")
[[ "$before" == 1 ]] || fail "company count $before"
ok "bootstrap_company (вымышленная компания)"

# 8. Остановка и повторный запуск: данные сохраняются (тома не удаляются).
"${C[@]}" down >/dev/null
start_and_check
after=$(q "select count(*) from core_company")
[[ "$after" == "$before" ]] || fail "persistence $before→$after"
ok "данные сохранились после down/up"

# 9. Антивирус: тестовая строка EICAR через сканер приложения (clamd в контейнере clamav).
if wait_healthy clamav 900; then
  "${C[@]}" exec -T backend python - <<'PY' || fail "clamav EICAR"
import django; django.setup()
from apps.documents.scanners import get_scanner, INFECTED, CLEAN
eicar = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
s = get_scanner()
assert s.scan(eicar).status == INFECTED, "EICAR не обнаружен"
assert s.scan(b"%PDF-1.4 clean").status == CLEAN
print("EICAR_FOUND")
PY
  ok "clamd: EICAR отклонён, чистый файл принят"
else
  fail "clamav не стал healthy за 15 минут"
fi

# 10. Секретов в образах нет.
for img in itfin-backend:local itfin-frontend:local; do
  out=$(docker history --no-trunc "$img"); grep -qiE "$PG_PW|$APP_PW|PASSWORD=|SECRET_KEY=" <<<"$out" && fail "history $img"
  out=$(docker inspect -f '{{json .Config.Env}}' "$img"); grep -qiE 'PASSWORD|SECRET|MFA_ENCRYPTION' <<<"$out" \
    && fail "env $img"
  cid=$(docker create "$img"); dir=$(mktemp -d)
  docker export "$cid" | tar -x -C "$dir" app 2>/dev/null || true; docker rm "$cid" >/dev/null
  bad=$(find "$dir/app" -path '*/node_modules' -prune -o \( -name '.env*' -o -name '*.pem' -o -name '*.key' \
        -o -name 'id_rsa*' -o -name '*.age' -o -name '*.dump' \) -print)
  [[ -z "$bad" ]] || { echo "$bad"; fail "файлы секретов в $img"; }
  grep -rIlE --exclude-dir=node_modules 'BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY|AGE-SECRET-KEY-1' "$dir/app" && fail "ключи в $img"
  grep -rIlF --exclude-dir=node_modules "$PG_PW" "$dir/app" && fail "пароль в $img"
  rm -rf "$dir"
done
ok "секретов в образах нет (history, env, файловая система /app)"

"${C[@]}" down -v >/dev/null
rm -rf .env.prod .env.prod.owner ci-tls ci-backups
echo "CONTAINERS_SMOKE_OK"
