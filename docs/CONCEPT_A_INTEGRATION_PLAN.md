# План интеграции Concept A (Claude Designer) в интерфейс IT-HONA FINANCE

Версия 0.1 от 13.12.2026. Владелец — AGENT-04. Статус: **план**. Ничего из него не применено.
Окончательное применение дизайна — только после утверждения директором (вопросы №19, №52).

## 0. Исходное положение

- **Материалы Designer в среду разработки не получены.** `IT-HONA_FINANCE_2027_DESIGN_HANDOFF_V1.3.zip` и
  `IT-HONA_FINANCE_2027_DESIGN_REPORT_CP3.md` не найдены при поиске по всей файловой системе. Анализ их содержимого
  не проводился и не выдумывался.
- План построен на нашей стороне:
  - карта страниц `docs/UI_PAGE_MAP.md` и её машиночитаемая выгрузка `docs/ui_map_ids.json`: 131 страница
    (T1 79, T2 44, T3 8), 59 модальных окон;
  - фактические маршруты backend.
- Когда файлы поступят:
  1. сверка — `python3 tools/diff_ui_maps.py <карта Designer> --out docs/DESIGN_INTEGRATION_DIFF_RESULT.md`
     (`DESIGN_INTEGRATION_DIFF.md`);
  2. корректировка трудоёмкости пакетов по фактическим макетам.
- Действующий интерфейс не заменяется до утверждения дизайна. Интеграция идёт в отдельной ветке
  `agent/04-concept-a` за флагом сборки `NEXT_PUBLIC_UI_THEME=concept-a`. Флаг по умолчанию выключен.

## 1. Обязательные правила интеграции

1. **Финансовое ядро Claude Code сохраняется.** Расчёты, остатки, резервы, статусы, права и проводки остаются на
   backend: `ledger`, `treasury`, `requests` и другие. Интерфейс только показывает ответы API и отправляет команды.
2. **Демонстрационная финансовая логика Designer в backend и во frontend не переносится.** Из прототипа берутся
   разметка, компоненты, токены, состояния и тексты. Вычисления сумм, балансов и статусов из прототипа
   удаляются и заменяются вызовами API.
3. **Браузерные хранилища не являются источником финансовых данных.** `localStorage`, `sessionStorage` и `indexedDB`
   во всём приложении запрещены. Действуют две автоматические проверки:
   - правило ESLint `no-restricted-globals` / `no-restricted-properties` в `frontend/.eslintrc.json`;
   - unit-тест `frontend/tests/unit/no-browser-storage.test.ts`. Он падает, даже если правило отключено
     комментарием в файле.

   Тема и язык хранятся в cookie и на сервере (`PATCH /auth/me` — настройки профиля), как сейчас.
4. **Деньги — строки Decimal** через существующий компонент `Money` и форматтер. Арифметики с плавающей точкой нет.
5. **Права — с сервера.**
   - Скрытие в интерфейсе защитой не считается.
   - Каждый экран, закрытый ролью, проверяется тестом: API отвечает 404, раздела нет, сообщение об ошибке не
     раскрывает существование объекта.
6. **Три языка (ru, en, tg), светлая и тёмная темы, desktop / tablet / phone.**
   - Цвета — только согласованные директором.
   - До их получения — нейтральные токены `DESIGN_SYSTEM.md`.
7. **Идемпотентность команд не ослабляется:** `Idempotency-Key` и синхронная защита от двойного нажатия
   (`useCommand`, исправление D-32).

## 2. Пакеты

Трудоёмкость — рабочие дни одного исполнителя AGENT-04 при готовых макетах, без ожидания решений.
API — фактические маршруты backend (`backend/apps/*/api/urls.py`, все под `/api/v1`). Ссылки на столбец API
карты страниц — в `docs/ui_map_ids.json`.

Каждый пакет проходит **общие критерии приёмки**:
- `tsc`, `lint`, `build`;
- `vitest`;
- Playwright на имитации;
- `e2e-real` против настоящего backend, без новых падений;
- axe (WCAG 2.1 A/AA) без нарушений critical/serious на страницах пакета, в светлой и тёмной теме;
- тексты на ru/en/tg без пропусков (`tests/unit/i18n.test.ts`);
- профили phone/tablet/desktop в Playwright;
- `UI_ACCEPTANCE_CHECKLIST.md` по страницам пакета;
- независимая проверка AGENT-05.

Ниже — дополнительные критерии.

| № | Пакет | Страницы T1 (ID) | Зависимости | Дни | Ответственный | API |
|---|---|---|---|---|---|---|
| 1 | Дизайн-система и оболочка | P-900, P-901, P-903, P-904 + меню ролей (§18 карты), модальные окна-основы M-001, M-002 | утверждённые токены и цвета (№19), утверждение комплекта (№52) | 4 | AGENT-04 | `notifications`, `notifications/unread-count`, `notifications/read-all`, `auth/me` |
| 2 | Авторизация и безопасность | P-001…P-009 | пакет 1 | 3 | AGENT-04, проверка AGENT-01 | `auth/csrf`, `auth/login`, `auth/2fa/verify`, `auth/2fa/setup`, `auth/2fa/confirm`, `auth/2fa/step-up`, `auth/2fa/recovery-codes/regenerate`, `auth/change-password`, `auth/me`, `auth/sessions`, `auth/sessions/{id}/terminate`, `auth/logout` |
| 3 | Панель директора | P-010 | 1, 2 | 3 | AGENT-04 | `treasury/summary`, `payment-requests?approval_status=…`, `transfers?status=…`, `receivables`, `notifications/unread-count`, `reports/{code}` |
| 4 | Кассы и денежные счета | P-020…P-032, P-034…P-036 (16) | 1, 2 | 6 | AGENT-04, проверка AGENT-02 | `money-accounts`, `money-accounts/{id}`, `…/operations`, `…/opening-balance`, `…/activate`, `…/deactivate`, `transfers`, `transfers/instant`, `transfers/{id}/send`, `…/confirm-receipt`, `…/report-discrepancy`, `…/resolve-discrepancy`, `…/cancel`, `cash-reconciliations`, `cash-reconciliations/preview`, `…/explain`, `…/request-adjustment`, `fx-exchanges`, `fx-exchanges/quote`, `fx-rates`, `fx-rates/sync`, `reservations` |
| 5 | Заявки и оплаты | P-040…P-046 | 1, 2, 4 | 6 | AGENT-04, проверка AGENT-03 | `payment-requests`, `payment-requests/{id}`, команды `…/{submit, withdraw, approve, reject, return, cancel, assign, close, reopen, request-additional-approval, approve-additional, decline-additional, submit-for-verification}`, `…/close-check`, `…/print`, `…/payments`, `…/supplier-refunds`, `…/corrections` |
| 6 | Проекты и бюджеты | P-065…P-070 | 1, 2, 5 | 4 | AGENT-04, проверка AGENT-03 | `projects`, `projects/{id}`, `projects/{id}/budgets`, `projects/{id}/budget-status`, `projects/{id}/budget-overruns`, `projects/{id}/finance`, `projects/{id}/contracts`, `contracts/{id}`, `contracts/{id}/stages`, `contracts/{id}/amendments`, `budgets/{id}`, `budgets/{id}/approve`, `projects/lookup` |
| 7 | Поступления и задолженность | P-075…P-079, P-085, P-086 | 1, 2, 4 | 4 | AGENT-04, проверка AGENT-03 | `customers`, `customers/{id}`, `customer-receipts`, `customer-receipts/{id}`, `customer-receipts/allocation-summary`, `customer-refunds`, `work-acceptances`, `receivables`, `suppliers`, `suppliers/{id}`, `payables`, `payables/suppliers/{id}`, `payables/invoices` |
| 8 | Документы и подотчёт | P-047…P-050, P-055…P-060 (10) | 1, 2, 5 | 5 | AGENT-04, проверка AGENT-01 (файлы) и AGENT-03 | `payment-requests/{id}/documents`, `…/documents/{doc}/verify`, `…/documents/{doc}/reject`, `…/expense-recognitions`, `documents/files`, `documents/files/{id}`, `…/content`, `…/link`, `documents/download/{token}`, `expense-categories/{id}/required-documents`, `accountable/balances`, `accountable/issues`, `accountable/returns`, `accountable/returns/{id}/confirm-receipt`, `accountable/employees/{id}`, `adjustments`, `adjustments/{id}`, `…/approve`, `…/reject` |
| 9 | Интерфейсы сотрудников | P-011…P-014 | 1, 2, 4, 5, 8 | 3 | AGENT-04 | те же ресурсы с серверной фильтрацией по роли: `transfers`, `payment-requests`, `accountable/*`, `notifications` |
| 10 | Отчёты и администрирование | P-110, P-140, P-143…P-145, P-161, P-180…P-188 (15) | 1, 2 | 6 | AGENT-04, проверка AGENT-01 и AGENT-02 | `expense-categories`, `periods`, `periods/close-check`, `periods/close`, `periods/{id}/reopen`, `journal-entries`, `journal-entries/{id}`, `chart-of-accounts`, `trial-balance`, `history/*`, `settings/company`, `users`, `users/{id}`, `users/{id}/{action}`, `currencies`, `audit/events`, `audit/integrity`, `security/login-attempts`, `backups/status`, `reports`, `reports/{code}`, `reports/{code}/exports` |

Итого 79 страниц T1 (4 + 9 + 1 + 16 + 7 + 6 + 7 + 10 + 4 + 15) и **44 рабочих дня** одного исполнителя.
Пакеты 4, 5, 7, 8 и 10 идут параллельно после пакетов 1–2.

### Дополнительные критерии приёмки по пакетам

1. **Оболочка.**
   - Токены вынесены в CSS-переменные. Замена палитры — один файл.
   - Переключение темы и языка без перезагрузки.
   - Меню строится по роли с сервера (`auth/me`).
   - Конфиденциальные пункты (1005, 1010, личные расчёты) у ролей кроме CEO отсутствуют в разметке, а не скрыты стилем.
2. **Авторизация.**
   - Вход, 2FA, привязка 2FA и смена пароля проходят в `e2e-real`.
   - Неверный пароль и неизвестный адрес отвечают одинаково.
   - Блокировка после попыток показывается с таймером.
   - step-up для чувствительных команд (M-001).
3. **Панель директора.**
   - Все суммы совпадают с `treasury/summary` и `reports/*`; строка «свободные средства = остаток − резерв» —
     с сервера, не вычисляется в браузере.
   - Сценарий на телефоне одной рукой (MASTER_DESIGN_PROMPT §11.6).
4. **Кассы.**
   - Передача 1005 ↔ 1010 подтверждается одним действием.
   - Остальные передачи — «в пути» до подтверждения.
   - Сверка и обмен — числа только из ответа сервера.
   - Кассир не видит 1005/1010: 404 и отсутствие в списках.
5. **Заявки.**
   - Три оси статусов и закрытие показываются раздельно.
   - Превышение лимита и бюджета — по ответу сервера (`budget_exceeded`, `reason_required`).
   - Двойное нажатие — одна команда.
6. **Проекты.**
   - Блок финансов проекта (D-39) — числа экрана = `projects/{id}/finance`, как в `projects-real.sh` AGENT-05.
7. **Поступления.**
   - Распределение поступления (решение №82): все шесть сценариев `e2e-real` зелёные.
   - Автоматического распределения нет.
8. **Документы.**
   - Загрузка с камеры и из файла.
   - Отказ антивируса (422) и недоступность антивируса (503) показываются понятно.
   - Признание расхода только после проверки (решение №37).
9. **Сотрудники.**
   - Каждый видит только своё: проверка на чужих id — 404.
   - Суммы без права — не выводятся.
10. **Отчёты и администрирование.**
    - Экспорт PDF/Excel соблюдает права.
    - Закрытие и переоткрытие периода — с подтверждением.
    - Пользователи и роли меняет только CEO.

## 3. Внутренний график к 01.01.2027 (целевой, не гарантированный)

| Даты | Что | Условие |
|---|---|---|
| до получения файлов | сверка карт готова к запуску (`tools/diff_ui_maps.py`); запрет браузерных хранилищ действует; сценарий проверки устройств (`DEVICE_ACCEPTANCE_SCENARIO.md`) | — |
| день 0 | получение V1.3 и CP3 → `DESIGN_INTEGRATION_DIFF_RESULT.md`, уточнение дней | файлы переданы в репозиторий или в сессию |
| день 0 — 20.12 | утверждение дизайна директором (№19, №52) | решение директора |
| 20.12–23.12 | пакеты 1–2 | утверждение |
| 23.12–28.12 | пакеты 3–8 параллельно двумя потоками; пакеты 9–10 | — |
| 28.12–30.12 | независимая проверка AGENT-05, проверка на реальных устройствах | устройства (iPhone, Android, планшет) |
| 31.12 | решение директора о пилоте (GATE-P) | сервер (№9) |

**Риск.** 44 дня работы одного исполнителя не помещаются в 10 календарных дней. Нужно хотя бы одно из трёх:
- параллельная работа нескольких исполнителей по пакетам;
- перенос части страниц T1 с малой частотой использования на второй этап пилота — решение директора;
- перенос даты.

Без решения директора состав T1 не сокращается. При нехватке времени срок переносится.

## Подготовка без замены интерфейса (STAGE 3, 14.12.2026)

- **Слой токенов** `frontend/src/styles/concept-a.css` — подмена только значений из контракта `tokens.css`, включается флагом окружения `UI_CONCEPT=a` (атрибут `data-ui-concept="a"`), по умолчанию выключен. Значения пусты до утверждения дизайна директором и решения №19 — действует нейтральная палитра. Тест `tests/unit/concept-a.test.ts`: в слое нет имён вне контракта, все правила под флагом, флаг читается только из окружения.
- **Сопоставление страниц с API и ролями**: `docs/CONCEPT_A_PAGE_API_MAP.md` (79 страниц T1, только существующие маршруты).
- **Регрессия адаптивности**: `frontend/tests/e2e/widths.spec.ts` (8 ширин), `docs/MOBILE_DEVICE_ACCEPTANCE.md`.
- **Требования к STAGING**: `docs/FRONTEND_STAGING.md`.
- Оболочка, навигация по ролям и общие компоненты — действующие (`src/components/shell`, `src/lib/nav`, `src/components/ui`); макеты Concept A применяются к ним заменой значений токенов и разметки по пакетам 1–10 после утверждения. Демонстрационная финансовая логика и localStorage прототипа не переносятся (правило ESLint и `no-browser-storage.test.ts`).
