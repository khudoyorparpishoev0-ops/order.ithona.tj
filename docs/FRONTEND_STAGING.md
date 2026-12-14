# Frontend в STAGING — требования и ожидания к серверному контуру

Владелец: AGENT-04. Дата: 14.12.2026 (STAGE 3 §15, §38). Конфигурацию Nginx, Docker Compose и секретов ведёт AGENT-01; здесь — что ожидает от них интерфейс.

## 1. Сборка и запуск

- Сборка: `npm ci && npm run build` (production-режим Next.js); запуск в образе `infra/frontend.Dockerfile` — `next start -p 3000`.
- Исходные карты в браузер не отдаются: `productionBrowserSourceMaps: false` в `next.config.ts`; проверяет `tests/unit/build-output.test.ts` (после сборки).
- В сборку не попадают mock-сервер, демо-пароль и названия закрытых разделов в клиентских файлах — тот же тест.
- Отладочного режима нет: `next start` всегда production; заголовок `X-Powered-By` выключен.

## 2. Переменные окружения (читаются при запуске, в образ не вшиваются)

| Переменная | Значение в STAGING | Назначение |
|---|---|---|
| `API_BASE_URL` | внутренний адрес backend в сети Docker, например `http://backend:8000` | серверные запросы Next.js и прокси `/api/v1` |
| `UI_CONCEPT` | **не задавать** | включает слой токенов Concept A (`a`); до утверждения дизайна директором не используется |
| `USE_MOCK_API` | **не задавать** | только для разработки и тестов |
| `NEXT_TELEMETRY_DISABLED` | `1` | без отправки телеметрии |

Секретов frontend не хранит: сессия — cookie backend.

## 3. Ожидания к Nginx (AGENT-01)

- `/api/` направляется прямо в backend, остальное — во frontend.
- Уже задано в `infra/nginx`: `Strict-Transport-Security`, `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`. Frontend дублирует их и добавляет `Permissions-Policy` и `Cache-Control: no-store` для страниц.
- **Content-Security-Policy** для страниц (предложение, требует проверки на STAGING, т. к. Next.js вставляет встроенные скрипты гидратации):
  `default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'`.
  Внешних источников (CDN, шрифтов, аналитики) интерфейс не использует. Ужесточение до `nonce` вместо `'unsafe-inline'` — задача T2.
- Ответы backend с документами сохраняют собственный CSP (`FORWARD_RESPONSE` в прокси).
- Ограничение размера тела запроса — уже `client_max_body_size 21m` (лимит документов 20 МБ).

## 4. Проверка после установки (smoke интерфейса)

1. `/login` открывается по HTTPS, сертификат действителен, в ответе есть заголовки раздела 3.
2. Вход и второй фактор тестового пользователя проходят; после входа — панель роли.
3. В инструментах разработчика браузера нет файлов `.map` и сообщений об ошибках.
4. Прямая ссылка на закрытый раздел под кассиром — «не найдено».
5. Переключение ru / en / tg и тёмной темы работает.
