# Образ backend IT-HONA FINANCE (gunicorn, celery worker и beat — один образ, разные команды).
# Собирается и запускается в GitHub CI (задание containers); локально Docker-демона нет.
FROM python:3.13-slim-bookworm

# HOME=/tmp: корень контейнера только для чтения; gunicorn (управляющий сокет), fontconfig и celery пишут в HOME.
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 HOME=/tmp \
    DJANGO_SETTINGS_MODULE=config.settings

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

# WeasyPrint (PDF-отчёты): Pango, HarfBuzz (включая subset — нужен будущим версиям), шрифты с кириллицей.
# postgresql-client-16 — для резервного копирования/восстановления из того же образа: версия pg_dump обязана
# совпадать с сервером (postgres:16). В Debian bookworm клиент 15, поэтому — официальный репозиторий PostgreSQL
# (PGDG; ключ репозитория поставляется пакетом postgresql-common). Сборка падает, если клиент не 16.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b libharfbuzz-subset0 libfontconfig1 \
      fonts-dejavu-core fonts-liberation2 shared-mime-info \
      age ca-certificates postgresql-common \
 && /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y \
 && apt-get install -y --no-install-recommends postgresql-client-16 \
 && pg_dump --version | grep -q ' 16\.' \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
RUN pip install --no-cache-dir uv==0.5.*
COPY pyproject.toml ./
RUN uv pip install --system --no-cache -r pyproject.toml
COPY . .

# Непривилегированный пользователь; файловая система контейнера — только чтение (compose: read_only).
RUN useradd --system --uid 10001 --home-dir /app app && mkdir -p /app/var/documents /app/var/backups /app/var/restore && chown -R app /app/var
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"]
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--timeout", "60", "--access-logfile", "-"]
