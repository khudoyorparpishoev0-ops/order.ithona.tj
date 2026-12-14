# Инструкция установки STAGING на физический сервер компании

Владелец: AGENT-01. Дата: 15.12.2026. Контур: **STAGING** (испытания на вымышленных данных), не production.

> Ни один шаг этой инструкции не выполнялся на сервере компании. Установка, подключение к серверу и
> открытие доступа из сети — только после отдельного разрешения генерального директора. Чистая установка
> теми же скриптами проверяется в GitHub CI (задание `staging`); это одноразовый раннер GitHub, а не сервер компании.

Обозначения: `$` — команда администратора на ВМ; `R` — каталог с проверенной версией (`/srv/itfin`).

## 1. Виртуальная машина
Создать ВМ по `docs/SERVER_REQUIREMENTS.md` (рекомендуется 8 vCPU, 16 ГБ RAM, 500 ГБ SSD + отдельный диск
копий ≥ 250 ГБ). Отдельная ВМ только для STAGING: не совмещать с HONA One, IT-HONA CORE и другими системами.

## 2. Ubuntu Server 24.04 LTS
Минимальная установка, OpenSSH. Затем:
```bash
sudo apt update && sudo apt full-upgrade -y
sudo apt install -y unattended-upgrades chrony git openssl age curl ufw fail2ban
sudo timedatectl set-timezone Asia/Dushanbe    # данные в UTC, отображение — Asia/Dushanbe
timedatectl                                     # «System clock synchronized: yes»
```

## 3. Сеть
Статический адрес во внутренней сети/VLAN, DNS-имя во внутренней зоне. Адрес нужен в `STAGING_BIND_ADDR`:
nginx слушает **только его**; скрипты принимают только частные диапазоны и loopback (10/8, 172.16/12, 192.168/16, 127/8, fc00::/7, ::1), а `0.0.0.0`, `::` и публичные адреса отклоняют. Публикация в интернет — запрещена без разрешения.

## 4. SSH
```bash
# ключ администратора уже в ~/.ssh/authorized_keys
sudo sed -i 's/^#\?PasswordAuthentication.*/PasswordAuthentication no/; s/^#\?PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config
sudo systemctl restart ssh
sudo systemctl enable --now fail2ban
```

## 5. Межсетевой экран
```bash
sudo ufw default deny incoming && sudo ufw default allow outgoing
sudo ufw allow from <сеть_администраторов> to any port 22 proto tcp
sudo ufw allow from <внутренняя_сеть_или_VPN> to any port 443 proto tcp
sudo ufw allow from <внутренняя_сеть_или_VPN> to any port 80 proto tcp
sudo ufw enable && sudo ufw status verbose
```
Docker публикует только порты nginx на `STAGING_BIND_ADDR` (внутренний адрес); БД, Redis и Prometheus наружу
не публикуются.

## 6. Docker
Docker Engine и плагин compose v2 — из официального репозитория Docker (docs.docker.com/engine/install/ubuntu).
```bash
docker --version && docker compose version
```

## 7. Получение проверенной версии
```bash
sudo mkdir -p /srv/itfin && sudo chown "$USER" /srv/itfin
git clone https://github.com/<организация>/order.ithona.tj.git /srv/itfin
cd /srv/itfin && git checkout --detach <SHA>     # только SHA с зелёным GitHub Actions
git log -1 --format='%H %s'
```

## 8. Предварительная проверка
```bash
FIN_BACKUP_TARGET=/mnt/itfin-backups bash infra/staging/preflight.sh   # итог PREFLIGHT_OK
```
`FAIL` по CPU/RAM/диску/DNS/времени — установку не начинать; `WARN` — оценить с ответственным.

## 9. Секреты
```bash
sudo mkdir -p /etc/itfin-staging && sudo cp infra/staging/.env.staging.example /etc/itfin-staging/staging.env
sudoedit /etc/itfin-staging/staging.env             # имя сервера, внутренний адрес
sudo bash infra/staging/gen-secrets.sh              # уникальные случайные значения; повторный запуск их не меняет
```
Ключ копий: на **отдельном** компьютере ответственного `age-keygen -o itfin-staging-backup.key`; публичный
ключ (`age1…`) положить на сервер в `/etc/itfin-staging/secrets/backup_age_recipients`. Закрытый ключ хранится
вне сервера (у директора и в сейфе), на сервер приносится только на время восстановления.
Офлайн-ключ восстановления доступа директора — см. `docs/DEPLOYMENT_GUIDE.md` п. 8.

## 10. HTTPS
Сертификат на имя сервера: `/etc/itfin-staging/tls/fullchain.pem` и `privkey.pem` (права 644/600 у root;
каталог доступен docker). Источник сертификата (внутренний УЦ и т. п.) согласуется с директором.

## 11. Установка и миграции
```bash
sudo bash infra/staging/install-staging.sh          # итог INSTALL_OK <SHA>
```
Скрипт: preflight → секреты → сборка образов → postgres/redis/clamav → миграции ролью `fin_migrate`
(права `fin_owner` только в этом одноразовом контейнере) → запуск → проверка состояния.

## 12. Тестовая компания и директор
```bash
cd /srv/itfin
sudo docker compose -p itfin-staging -f infra/docker-compose.staging.yml --profile maint run --rm \
  -e DB_APP_SET_ROLE=fin_owner maint bootstrap_company --name "Учебная компания" --ceo-email <адрес>
```
Временный пароль показывается один раз — передать директору лично. Данные — только вымышленные.

## 13. Двухфакторная авторизация
Первый вход директора: пароль → привязка приложения-аутентификатора (QR) → смена временного пароля →
сохранение резервных кодов. Без второго фактора API не даёт доступа (проверено в CI). Сотрудников создаёт
директор в интерфейсе; 2FA обязательна для всех (решение №9). Сброс и восстановление — `docs/THREAT_MODEL_R93.md` §7.

## 14. Запуск и остановка сервисов
```bash
sudo bash infra/staging/start-staging.sh            # up + проверка
sudo bash infra/staging/stop-staging.sh             # stop; тома и данные сохраняются (down -v не выполняется никогда)
sudo docker compose -p itfin-staging -f infra/docker-compose.staging.yml --profile monitoring up -d   # мониторинг
```

## 15. Проверка состояния
```bash
sudo bash infra/staging/healthcheck.sh              # healthy: postgres redis clamav backend worker frontend nginx;
                                                    # DB_SECURITY_OK (web); HEALTH_OK (HTTPS /healthz)
```

## 16. Резервное копирование
```bash
sudo bash infra/staging/backup.sh --export          # база + документы, шифрование публичным ключом age,
                                                    # копия на FIN_BACKUP_TARGET со сверкой SHA256SUMS
```
Расписание (cron root): ежечасно `backup.sh`, ежедневно `backup.sh --export`; ежедневная проверка
`infra/backup/verify.sh`. Учебное восстановление — не реже раза в месяц (раздел 18 или `restore.sh` без `--swap`).

## 17. Обновление
```bash
sudo bash infra/staging/update-staging.sh <полный SHA>
```
Проверяет: SHA в ветке `origin/develop`; GitHub Actions зелёные; список новых миграций и их обратимость;
**копия до обновления** (без неё — остановка); отпечаток книги до/после (`db_fingerprint`); healthcheck.
Каждое обновление — в `/var/lib/itfin-staging/update.log`.

## 18. Восстановление и откат
```bash
# восстановление копии в НОВУЮ базу (рабочая не тронута), со сверкой документов по sha256
sudo FIN_RESTORE_IDENTITY=/media/key/itfin-staging-backup.key bash infra/staging/restore.sh <fin-backup-…>
# замена рабочей базы копией (подтверждение словом SWAP; прежняя база сохраняется как fin_staging_pre_*)
sudo FIN_RESTORE_IDENTITY=… bash infra/staging/restore.sh <fin-backup-…> --swap
# откат обновления
sudo bash infra/staging/rollback.sh
```
Откат без обещаний: если обновление добавило миграции без обратной операции, откат — только восстановлением
копии, снятой перед обновлением; операции после обновления остаются в сохранённой базе `fin_staging_pre_*`,
решение об их судьбе принимает директор. Ключ age после восстановления удалить с сервера.

---
Эксплуатация (сетевая безопасность, ротация секретов, мониторинг, протокол восстановления после сбоев):
`docs/STAGING_OPERATIONS.md`. Модель угроз и остаточные риски: `docs/THREAT_MODEL_R93.md`.
