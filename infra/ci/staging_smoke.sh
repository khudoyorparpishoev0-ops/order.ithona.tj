#!/usr/bin/env bash
# ЧИСТАЯ УСТАНОВКА STAGING в GitHub CI (задание staging). Это НЕ физический сервер компании и НЕ развёртывание:
# одноразовый раннер GitHub, одноразовые вымышленные секреты, самоподписанный сертификат, вымышленная компания;
# по окончании всё удаляется. Проверяются настоящие скрипты infra/staging/*.sh и docker-compose.staging.yml.
# Строки CHECK_OK/CHECK_FAILED; любой отказ — ненулевой код возврата.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"; ST="$ROOT/infra/staging"
WORK="$(mktemp -d)"; export FIN_STAGING_ENV="$WORK/staging.env"
HOST=staging.ci.invalid
cat > "$FIN_STAGING_ENV" <<ENV
STAGING_HOSTNAME=$HOST
STAGING_BIND_ADDR=127.0.0.1
FIN_SECRETS_DIR=$WORK/secrets
FIN_TLS_DIR=$WORK/tls
FIN_STATE_DIR=$WORK/state
ENV
set -a
# shellcheck source=/dev/null
. "$FIN_STAGING_ENV"
set +a
C=(docker compose -p itfin-staging -f "$ROOT/infra/docker-compose.staging.yml")
ok() { echo "CHECK_OK $*"; }
fail() { trap - ERR; echo "CHECK_FAILED $*"; "${C[@]}" ps -a || true; "${C[@]}" logs --no-color --tail 80 || true; exit 1; }
trap 'fail "непредвиденная ошибка (строка $LINENO)"' ERR
grep -q "$HOST" /etc/hosts || echo "127.0.0.1 $HOST" | sudo tee -a /etc/hosts >/dev/null

# 1. Секреты (gen-secrets.sh), ключ копий age (закрытый — только у раннера, как «вне сервера»), сертификат.
bash "$ST/gen-secrets.sh" >/dev/null || fail "gen-secrets"
h1=$(sha256sum "$FIN_SECRETS_DIR/db_app_password")
again=$(bash "$ST/gen-secrets.sh")   # вывод в переменную: `cmd | grep -q` при pipefail даёт ложный отказ (SIGPIPE)
grep -q "есть: db_app_password" <<<"$again" || fail "gen-secrets повторно перезаписал секрет"
[ "$(sha256sum "$FIN_SECRETS_DIR/db_app_password")" = "$h1" ] || fail "значение секрета изменилось"
age-keygen -o "$WORK/age.key" 2>/dev/null; age-keygen -y "$WORK/age.key" > "$FIN_SECRETS_DIR/backup_age_recipients"
chmod 644 "$FIN_SECRETS_DIR/backup_age_recipients"
[ "$(stat -c %a "$FIN_SECRETS_DIR")" = 700 ] || fail "права каталога секретов"
ok "секреты созданы (уникальные, повторный запуск их не меняет), каталог 0700"
mkdir -p "$FIN_TLS_DIR"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=$HOST" -addext "subjectAltName=DNS:$HOST" \
  -keyout "$FIN_TLS_DIR/privkey.pem" -out "$FIN_TLS_DIR/fullchain.pem" 2>/dev/null
chmod 644 "$FIN_TLS_DIR"/*.pem

# 2. Защита от ошибок конфигурации до запуска.
for bad in 0.0.0.0 :: "[::]" ::0 8.8.8.8 172.32.0.1 100.64.0.1 fe80::1; do  # R93-F3
  sed "s/^STAGING_BIND_ADDR=.*/STAGING_BIND_ADDR=$bad/" "$FIN_STAGING_ENV" > "$WORK/bad.env"
  if FIN_STAGING_ENV="$WORK/bad.env" bash -c "source '$ST/common.sh'; require_staging_env" 2>"$WORK/bad.err"; then
    fail "адрес $bad принят"; fi
  grep -q "не является адресом внутренней сети" "$WORK/bad.err" || { cat "$WORK/bad.err"; fail "$bad отклонён не той проверкой"; }
done
ok "адреса вне частных диапазонов (0.0.0.0, ::, [::], ::0, публичные, CGNAT, link-local) отклоняются скриптами"

# 3. Чистая установка штатным скриптом (preflight раннера не равен серверу — только предупреждения).
FIN_PREFLIGHT_WARN_ONLY=1 bash "$ST/install-staging.sh" | tee "$WORK/install.log" | tail -3
grep -q INSTALL_OK "$WORK/install.log" || fail "install-staging.sh"
grep -q HEALTH_OK "$WORK/install.log" || fail "healthcheck"
ok "install-staging.sh: сборка, миграции под fin_migrate, все сервисы healthy, DB_SECURITY_OK (web), HTTPS /healthz"

# 4. R-93: процессы и роли.
pg() { "${C[@]}" exec -T postgres psql -X -U fin_dbadmin -d fin_staging -tAc "$1"; }
[ "$(pg "select rolcanlogin from pg_roles where rolname='fin_owner'")" = f ] || fail "fin_owner может входить"
[ "$(pg "select bool_or(rolsuper or rolbypassrls or rolcreaterole or rolcreatedb) from pg_roles where rolname in ('fin_app','fin_worker','fin_migrate','fin_maint')")" = f ] || fail "атрибуты ролей"
[ "$(pg "select pg_has_role('fin_app','fin_owner','MEMBER') or pg_has_role('fin_worker','fin_owner','MEMBER')")" = f ] || fail "fin_app/fin_worker входят в fin_owner"
ok "fin_owner NOLOGIN; fin_app/fin_worker без прав владельца; ни у одной роли приложения нет SUPERUSER/BYPASSRLS/CREATEROLE/CREATEDB"
for s in backend worker beat; do
  sec=$("${C[@]}" exec -T "$s" sh -c 'ls /run/secrets; env' 2>&1)
  for f in db_admin_password db_migrate_password db_maint_password db_backup_password; do
    grep -q "$f" <<<"$sec" && fail "$s видит секрет $f"
    grep -qF "$(cat "$FIN_SECRETS_DIR/$f")" <<<"$sec" && fail "$s содержит значение $f"
  done
done
ok "backend/worker/beat: нет паролей fin_dbadmin, fin_migrate, fin_maint, fin_backup (ни файлов, ни переменных)"
out=$("${C[@]}" exec -T backend python -c "
import django; django.setup()
from apps.core.owner import owner_alias, OwnerAccessForbidden
try:
    with owner_alias(): print('OWNER_ALIAS_AVAILABLE')
except OwnerAccessForbidden: print('OWNER_ALIAS_FORBIDDEN')
from django.db import connection
c=connection.cursor(); c.execute(\"select session_user, current_user, current_setting('fin.env', true)\"); print(*c.fetchone())
" 2>&1)
echo "$out"
grep -q OWNER_ALIAS_FORBIDDEN <<<"$out" || fail "owner_alias доступен веб-процессу"
grep -q "fin_app fin_app staging" <<<"$out" || fail "веб-процесс: роль/метка окружения"
ok "веб-процесс: owner_alias запрещён; session_user=fin_app; fin.env=staging"
probe='import django; django.setup(); print("SETTINGS_" + "LOADED")'   # маркер не совпадает с текстом кода в трассировке
out=$("${C[@]}" run --rm --no-deps -T backend python -c "$probe" 2>&1 || true)
grep -q SETTINGS_LOADED <<<"$out" || { echo "$out"; fail "контрольный запуск backend без лишних секретов не загрузил настройки"; }
out=$("${C[@]}" run --rm --no-deps -T -e DB_MIGRATE_PASSWORD=x backend python -c "$probe" 2>&1 || true)
grep -q SETTINGS_LOADED <<<"$out" && fail "backend загрузил настройки при наличии пароля миграций"
grep -q "R-93" <<<"$out" || { echo "$out"; fail "backend отказал не по причине R-93"; }
ok "backend отказывается стартовать при наличии привилегированного секрета"

# 5. Вымышленная компания и директор (служебная команда maint, права владельца только в этом процессе).
"${C[@]}" --profile maint run --rm -T -e DB_APP_SET_ROLE=fin_owner maint \
  bootstrap_company --name "Учебная компания STAGING CI" --ceo-email ceo@example.invalid > "$WORK/boot.txt" || fail "bootstrap_company"
TEMP_PW=$(sed -n 's/^Временный пароль (показывается один раз): //p' "$WORK/boot.txt"); rm -f "$WORK/boot.txt"
[ -n "$TEMP_PW" ] || fail "временный пароль не получен"
ok "bootstrap_company через maint (пароль в журнал CI не печатается)"

# 6. Вход с 2FA через HTTPS (nginx) и синтетические операции.
cat > "$WORK/api.py" <<'PY'
import base64, hashlib, hmac, http.cookiejar, json, os, ssl, struct, sys, time, urllib.request, uuid
HOST, CA, STATE = os.environ["HOST"], os.environ["CA"], os.environ["STATE"]
BASE = f"https://{HOST}"
ctx = ssl.create_default_context(cafile=CA)
jar = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx), urllib.request.HTTPCookieProcessor(jar))
st = json.load(open(STATE)) if os.path.exists(STATE) else {}
def csrf(): return next((c.value for c in jar if c.name == "csrftoken"), "")
def call(method, path, body=None, idem=False, expect=(200, 201, 204)):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    r.add_header("Content-Type", "application/json"); r.add_header("Referer", BASE + "/")
    r.add_header("X-CSRFToken", csrf())
    if idem: r.add_header("Idempotency-Key", str(uuid.uuid4()))
    try:
        with op.open(r) as resp: code, raw = resp.status, resp.read()
    except urllib.error.HTTPError as e: code, raw = e.code, e.read()
    if code not in expect: sys.exit(f"{method} {path}: {code} {raw[:300]!r}")
    return json.loads(raw) if raw else None
def totp(secret):  # RFC 6238, ждём новый 30-секундный шаг, чтобы код не совпал с уже использованным
    last = st.get("counter", 0)
    while (c := int(time.time()) // 30) <= last: time.sleep(1)
    st["counter"] = c
    k = base64.b32decode(secret + "=" * (-len(secret) % 8))
    h = hmac.new(k, struct.pack(">Q", c), hashlib.sha1).digest(); o = h[-1] & 15
    return "%06d" % ((struct.unpack(">I", h[o:o + 4])[0] & 0x7fffffff) % 10**6)
call("GET", "/api/v1/auth/csrf")
phase = sys.argv[1]
if phase == "first":
    r = call("POST", "/api/v1/auth/login", {"email": "ceo@example.invalid", "password": os.environ["TEMP_PW"]})
    assert r["mfa_required"] is True and r["mfa_enrolled"] is False, r
    call("GET", "/api/v1/money-accounts", expect=(401, 403))  # без второго фактора — отказ
    secret = call("POST", "/api/v1/auth/2fa/setup")["secret"]
    codes = call("POST", "/api/v1/auth/2fa/confirm", {"code": totp(secret)})["recovery_codes"]
    assert len(codes) >= 8
    new_pw = base64.urlsafe_b64encode(os.urandom(24)).decode()
    call("POST", "/api/v1/auth/change-password", {"current_password": os.environ["TEMP_PW"], "new_password": new_pw})
    acc = call("POST", "/api/v1/money-accounts", {"kind": "BANK", "name": "Банк STAGING CI", "currency": "TJS"}, idem=True)
    call("POST", f"/api/v1/money-accounts/{acc['id']}/opening-balance",
         {"amount": "12345.67", "date": time.strftime("%Y-%m-%d")}, idem=True)
    st.update(secret=secret, pw=new_pw, acc=acc["id"])
    print("FIRST_OK")
else:
    r = call("POST", "/api/v1/auth/login", {"email": "ceo@example.invalid", "password": st["pw"]})
    assert r["mfa_enrolled"] is True, r
    call("POST", "/api/v1/auth/2fa/verify", {"code": totp(st["secret"])})
    acc = call("GET", f"/api/v1/money-accounts/{st['acc']}")
    print("ACCOUNT", json.dumps({k: acc.get(k) for k in ("kind", "currency", "balance", "available")}, ensure_ascii=False))
    print("AGAIN_OK")
json.dump(st, open(STATE, "w"))
PY
export HOST CA="$FIN_TLS_DIR/fullchain.pem" STATE="$WORK/api-state.json" TEMP_PW
python3 "$WORK/api.py" first | tee "$WORK/first.txt" | tail -1; grep -q FIRST_OK "$WORK/first.txt" || fail "вход с 2FA и операции"
ok "HTTPS: вход паролем → без 2FA доступ закрыт → привязка TOTP → смена пароля → счёт BANK TJS → начальный остаток (step-up, Idempotency-Key)"
before=$(pg "select count(*)||':'||coalesce(sum(amount_base),0) from ledger_entry_line")
[ "${before%%:*}" -ge 2 ] || fail "проводка начального остатка не создана ($before)"
[ "$(pg "select count(*) from ledger_journal_entry e where (select sum(case when side='DEBIT' then amount_base else -amount_base end) from ledger_entry_line l where l.entry_id=e.id) <> 0")" = 0 ] \
  || fail "несбалансированная проводка"
ok "главная книга: строк/сумма = $before, все проводки сбалансированы"

# 7. Остановка и повторный запуск штатными скриптами: данные сохраняются, вход снова требует 2FA.
bash "$ST/stop-staging.sh" | tail -1
bash "$ST/start-staging.sh" | tail -1 | grep -q HEALTH_OK || fail "start-staging.sh"
after=$(pg "select count(*)||':'||coalesce(sum(amount_base),0) from ledger_entry_line")
[ "$after" = "$before" ] || fail "данные после перезапуска: $before → $after"
python3 "$WORK/api.py" again | tee "$WORK/again.txt" | tail -2; grep -q AGAIN_OK "$WORK/again.txt" || fail "повторный вход"
ok "stop/start: главная книга $after без изменений, повторный вход с TOTP, счёт на месте"

# 8. Резервная копия (зашифрована публичным ключом) и восстановление в новую базу со сверкой документов.
bash "$ST/backup.sh" | tee "$WORK/backup.log" | tail -1; grep -q BACKUP_OK "$WORK/backup.log" || fail "backup.sh"
B=$(sed -n 's/.*BACKUP_OK \(fin-backup-[^ ]*\).*/\1/p' "$WORK/backup.log" | tail -1)
FIN_RESTORE_IDENTITY="$WORK/age.key" bash "$ST/restore.sh" "$B" | tee "$WORK/restore.log" | tail -2
grep -q RESTORE_OK "$WORK/restore.log" || fail "restore.sh"
R=$(sed -n 's/.*RESTORE_OK в базу \([a-z0-9_]*\).*/\1/p' "$WORK/restore.log")
rr=$("${C[@]}" exec -T postgres psql -X -U fin_dbadmin -d "$R" -tAc "select count(*)||':'||coalesce(sum(amount_base),0) from ledger_entry_line")
[ "$rr" = "$before" ] || fail "восстановленная книга $rr ≠ $before"
[ "$("${C[@]}" exec -T postgres psql -X -U fin_dbadmin -d "$R" -tAc "select tableowner from pg_tables where tablename='ledger_journal_entry'")" = fin_owner ] || fail "владелец восстановленных таблиц"
ok "backup.sh → restore.sh: копия $B восстановлена в $R, книга совпадает ($rr), владелец объектов fin_owner"

# 9. Секретов в образах нет.
for img in $("${C[@]}" config --images | sort -u | grep '^itfin-'); do
  out=$(docker inspect -f '{{json .Config.Env}}' "$img"); grep -qiE 'PASSWORD=|SECRET_KEY=|MFA_ENCRYPTION_KEY=' <<<"$out" && fail "env $img"
  out=$(docker history --no-trunc "$img")
  for f in "$FIN_SECRETS_DIR"/*; do grep -qF "$(cat "$f")" <<<"$out" && fail "секрет $(basename "$f") в истории $img"; done
done
ok "в образах нет секретов (env, history)"

"${C[@]}" --profile ops --profile maint --profile restore down -v >/dev/null
rm -rf "$WORK"
echo "STAGING_SMOKE_OK (GitHub CI, не физический сервер)"
