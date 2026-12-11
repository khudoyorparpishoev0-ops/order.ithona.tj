// СГЕНЕРИРОВАНО scripts/gen-routes.mjs из docs/UI_PAGE_MAP.md — не править вручную.
// Таблица нужна только для навигации и раннего отказа; окончательную проверку прав всегда выполняет backend.
import type { PageDef } from "./types";

export const PAGES: readonly PageDef[] = [
  {
    "id": "P-001",
    "route": "/login",
    "title": {
      "ru": "Вход",
      "en": "Sign in",
      "tg": "Воридшавӣ"
    },
    "roles": [],
    "wave": "T1",
    "anonymous": true
  },
  {
    "id": "P-002",
    "route": "/login/2fa",
    "title": {
      "ru": "Код подтверждения",
      "en": "Verification code",
      "tg": "Рамзи тасдиқ"
    },
    "roles": [],
    "wave": "T1",
    "anonymous": true
  },
  {
    "id": "P-003",
    "route": "/setup-2fa",
    "title": {
      "ru": "Подключение 2FA",
      "en": "Set up 2FA",
      "tg": "Пайваст кардани 2FA"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-004",
    "route": "/change-password",
    "title": {
      "ru": "Смена пароля",
      "en": "Change password",
      "tg": "Иваз кардани рамз"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-005",
    "route": "/profile",
    "title": {
      "ru": "Профиль",
      "en": "Profile",
      "tg": "Профил"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-006",
    "route": "/profile/security",
    "title": {
      "ru": "Безопасность",
      "en": "Security",
      "tg": "Амният"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-007",
    "route": "/profile/login-history",
    "title": {
      "ru": "История входов",
      "en": "Login history",
      "tg": "Таърихи воридшавӣ"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-008",
    "route": "/profile/notifications",
    "title": {
      "ru": "Настройки уведомлений",
      "en": "Notification settings",
      "tg": "Танзими огоҳиномаҳо"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-009",
    "route": "/locked",
    "title": {
      "ru": "Экран блокировки",
      "en": "Locked",
      "tg": "Қулф"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-010",
    "route": "/dashboard",
    "title": {
      "ru": "Панель директора",
      "en": "CEO dashboard",
      "tg": "Лавҳаи директор"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-011",
    "route": "/dashboard",
    "title": {
      "ru": "Панель кассира",
      "en": "Cashier dashboard",
      "tg": "Лавҳаи хазинадор"
    },
    "roles": [
      "CASHIER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-012",
    "route": "/dashboard",
    "title": {
      "ru": "Панель бухгалтера",
      "en": "Accountant dashboard",
      "tg": "Лавҳаи муҳосиб"
    },
    "roles": [
      "ACCOUNTANT"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-013",
    "route": "/dashboard",
    "title": {
      "ru": "Панель главного инженера",
      "en": "Chief engineer dashboard",
      "tg": "Лавҳаи сармуҳандис"
    },
    "roles": [
      "CHIEF_ENGINEER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-014",
    "route": "/dashboard",
    "title": {
      "ru": "Мои заявки",
      "en": "My requests",
      "tg": "Дархостҳои ман"
    },
    "roles": [
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-020",
    "route": "/money",
    "title": {
      "ru": "Деньги компании",
      "en": "Company funds",
      "tg": "Маблағҳои ширкат"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-021",
    "route": "/money/ceo-cash",
    "title": {
      "ru": "Деньги у генерального директора",
      "en": "Cash held by the CEO",
      "tg": "Пул дар дасти директори генералӣ"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-022",
    "route": "/money/home-cash",
    "title": {
      "ru": "Домашняя касса",
      "en": "Home cash",
      "tg": "Хазинаи хонагӣ"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-023",
    "route": "/money/office-cash",
    "title": {
      "ru": "Офисная касса",
      "en": "Office cash",
      "tg": "Хазинаи идора"
    },
    "roles": [
      "CEO",
      "CASHIER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-024",
    "route": "/money/bank",
    "title": {
      "ru": "Банковские счета",
      "en": "Bank accounts",
      "tg": "Ҳисобҳои бонкӣ"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-025",
    "route": "/money/bank/:id",
    "title": {
      "ru": "Банковский счёт",
      "en": "Bank account",
      "tg": "Ҳисоби бонкӣ"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-026",
    "route": "/money/in-transit",
    "title": {
      "ru": "Деньги в пути",
      "en": "Funds in transit",
      "tg": "Пул дар роҳ"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-027",
    "route": "/transfers",
    "title": {
      "ru": "Передачи денег",
      "en": "Transfers",
      "tg": "Интиқоли маблағ"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-028",
    "route": "/transfers/:id",
    "title": {
      "ru": "Передача",
      "en": "Transfer",
      "tg": "Интиқол"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-029",
    "route": "/reconciliation",
    "title": {
      "ru": "Сверка кассы",
      "en": "Cash reconciliation",
      "tg": "Муқоисаи хазина"
    },
    "roles": [
      "CEO",
      "CASHIER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-030",
    "route": "/reconciliation/history",
    "title": {
      "ru": "История сверок",
      "en": "Reconciliation history",
      "tg": "Таърихи муқоисаҳо"
    },
    "roles": [
      "CEO",
      "CASHIER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-031",
    "route": "/fx",
    "title": {
      "ru": "Обмен валют",
      "en": "Currency exchange",
      "tg": "Мубодилаи асъор"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-032",
    "route": "/fx/rates",
    "title": {
      "ru": "Курсы валют",
      "en": "Exchange rates",
      "tg": "Қурби асъор"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-033",
    "route": "/fx/revaluation",
    "title": {
      "ru": "Переоценка валюты",
      "en": "Currency revaluation",
      "tg": "Азнавбаҳодиҳии асъор"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-034",
    "route": "/reservations",
    "title": {
      "ru": "Резервы",
      "en": "Reserved funds",
      "tg": "Маблағҳои захирашуда"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-035",
    "route": "/money/accounts",
    "title": {
      "ru": "Справочник денежных счетов",
      "en": "Money accounts",
      "tg": "Ҳисобҳои пулӣ"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-036",
    "route": "/money/opening-balances",
    "title": {
      "ru": "Начальные остатки",
      "en": "Opening balances",
      "tg": "Бақияҳои ибтидоӣ"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-040",
    "route": "/requests",
    "title": {
      "ru": "Заявки",
      "en": "Payment requests",
      "tg": "Дархостҳо"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-041",
    "route": "/requests/new",
    "title": {
      "ru": "Новая заявка",
      "en": "New request",
      "tg": "Дархости нав"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-042",
    "route": "/requests/:id/edit",
    "title": {
      "ru": "Редактирование заявки",
      "en": "Edit request",
      "tg": "Таҳрири дархост"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-043",
    "route": "/requests/:id",
    "title": {
      "ru": "Карточка заявки",
      "en": "Request",
      "tg": "Корти дархост"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-044",
    "route": "/approvals",
    "title": {
      "ru": "Очередь решений",
      "en": "Approval queue",
      "tg": "Навбати тасдиқ"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-045",
    "route": "/requests/:id/print",
    "title": {
      "ru": "Печатная форма заявки",
      "en": "Printable request",
      "tg": "Шакли чопии дархост"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-046",
    "route": "/payments/:id",
    "title": {
      "ru": "Оплата",
      "en": "Payment",
      "tg": "Пардохт"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-047",
    "route": "/documents",
    "title": {
      "ru": "Документы",
      "en": "Documents",
      "tg": "Ҳуҷҷатҳо"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-048",
    "route": "/documents/:id",
    "title": {
      "ru": "Документ",
      "en": "Document",
      "tg": "Ҳуҷҷат"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-049",
    "route": "/documents/verification",
    "title": {
      "ru": "Проверка документов",
      "en": "Document verification",
      "tg": "Санҷиши ҳуҷҷатҳо"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-050",
    "route": "/settings/document-requirements",
    "title": {
      "ru": "Обязательные документы",
      "en": "Required documents",
      "tg": "Ҳуҷҷатҳои ҳатмӣ"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-055",
    "route": "/accountable",
    "title": {
      "ru": "Подотчётные средства",
      "en": "Accountable funds",
      "tg": "Маблағҳои зериҳисоб"
    },
    "roles": [
      "CEO",
      "CASHIER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-056",
    "route": "/accountable/me",
    "title": {
      "ru": "Мой подотчёт",
      "en": "My accountable funds",
      "tg": "Зериҳисоби ман"
    },
    "roles": [
      "ACCOUNTANT"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-057",
    "route": "/accountable/employees/:id",
    "title": {
      "ru": "Подотчёт сотрудника",
      "en": "Employee accountable funds",
      "tg": "Зериҳисоби корманд"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-058",
    "route": "/adjustments",
    "title": {
      "ru": "Корректировки",
      "en": "Adjustments",
      "tg": "Ислоҳҳо"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-059",
    "route": "/adjustments/:id",
    "title": {
      "ru": "Запрос на корректировку",
      "en": "Adjustment request",
      "tg": "Дархости ислоҳ"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-060",
    "route": "/accountable/issue",
    "title": {
      "ru": "Выдача под отчёт",
      "en": "Issue accountable funds",
      "tg": "Додани маблағи зериҳисоб"
    },
    "roles": [
      "CEO",
      "CASHIER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-065",
    "route": "/projects",
    "title": {
      "ru": "Проекты",
      "en": "Projects",
      "tg": "Лоиҳаҳо"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-066",
    "route": "/projects/:id",
    "title": {
      "ru": "Карточка проекта",
      "en": "Project",
      "tg": "Корти лоиҳа"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-067",
    "route": "/projects/:id/contract",
    "title": {
      "ru": "Договор и этапы",
      "en": "Contract and stages",
      "tg": "Шартнома ва марҳилаҳо"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-068",
    "route": "/projects/:id/budget",
    "title": {
      "ru": "Бюджет проекта",
      "en": "Project budget",
      "tg": "Буҷети лоиҳа"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-069",
    "route": "/budgets",
    "title": {
      "ru": "Контроль бюджетов",
      "en": "Budget control",
      "tg": "Назорати буҷет"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-070",
    "route": "/projects/new",
    "title": {
      "ru": "Новый проект",
      "en": "New project",
      "tg": "Лоиҳаи нав"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-071",
    "route": "/projects/funding",
    "title": {
      "ru": "Межпроектное финансирование",
      "en": "Cross-project funding",
      "tg": "Маблағгузории байнилоиҳавӣ"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-072",
    "route": "/projects/:id/result",
    "title": {
      "ru": "Финансовый результат проекта",
      "en": "Project result",
      "tg": "Натиҷаи молиявии лоиҳа"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-075",
    "route": "/customers",
    "title": {
      "ru": "Заказчики",
      "en": "Customers",
      "tg": "Фармоишгарон"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-076",
    "route": "/customers/:id",
    "title": {
      "ru": "Карточка заказчика",
      "en": "Customer",
      "tg": "Корти фармоишгар"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-077",
    "route": "/receipts",
    "title": {
      "ru": "Поступления",
      "en": "Customer receipts",
      "tg": "Воридоти маблағ"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-078",
    "route": "/receipts/:id",
    "title": {
      "ru": "Поступление",
      "en": "Receipt",
      "tg": "Воридот"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-079",
    "route": "/receivables",
    "title": {
      "ru": "Дебиторская задолженность",
      "en": "Receivables",
      "tg": "Қарзи дебиторӣ"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-080",
    "route": "/receipts/expected",
    "title": {
      "ru": "Ожидаемые поступления",
      "en": "Expected receipts",
      "tg": "Воридоти интизорӣ"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-081",
    "route": "/receipts/refunds",
    "title": {
      "ru": "Возвраты заказчикам",
      "en": "Customer refunds",
      "tg": "Баргардониш ба фармоишгарон"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-085",
    "route": "/suppliers",
    "title": {
      "ru": "Поставщики",
      "en": "Suppliers",
      "tg": "Таъминкунандагон"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-086",
    "route": "/suppliers/:id",
    "title": {
      "ru": "Карточка поставщика",
      "en": "Supplier",
      "tg": "Корти таъминкунанда"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-087",
    "route": "/supplier-invoices",
    "title": {
      "ru": "Накладные поставщиков",
      "en": "Supplier invoices",
      "tg": "Борномаҳои таъминкунандагон"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-088",
    "route": "/supplier-invoices/:id",
    "title": {
      "ru": "Накладная поставщика",
      "en": "Supplier invoice",
      "tg": "Борнома"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-089",
    "route": "/payables",
    "title": {
      "ru": "Кредиторская задолженность",
      "en": "Payables",
      "tg": "Қарзи кредиторӣ"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-090",
    "route": "/loans",
    "title": {
      "ru": "Займы",
      "en": "Loans",
      "tg": "Қарзҳо"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-091",
    "route": "/loans/:id",
    "title": {
      "ru": "Карточка займа",
      "en": "Loan",
      "tg": "Корти қарз"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-092",
    "route": "/supplier-advances",
    "title": {
      "ru": "Авансы поставщикам",
      "en": "Supplier advances",
      "tg": "Пешпардохт ба таъминкунандагон"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-095",
    "route": "/employees",
    "title": {
      "ru": "Сотрудники",
      "en": "Employees",
      "tg": "Кормандон"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT",
      "CHIEF_ENGINEER"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-096",
    "route": "/employees/:id",
    "title": {
      "ru": "Карточка сотрудника",
      "en": "Employee",
      "tg": "Корти корманд"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-097",
    "route": "/timesheets",
    "title": {
      "ru": "Табели",
      "en": "Timesheets",
      "tg": "Табелҳо"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT",
      "CHIEF_ENGINEER"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-098",
    "route": "/timesheets/:id",
    "title": {
      "ru": "Табель",
      "en": "Timesheet",
      "tg": "Табел"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT",
      "CHIEF_ENGINEER"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-099",
    "route": "/timesheets/import",
    "title": {
      "ru": "Импорт табеля из Excel",
      "en": "Import timesheet",
      "tg": "Воридоти табел аз Excel"
    },
    "roles": [
      "CHIEF_ENGINEER"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-100",
    "route": "/payroll",
    "title": {
      "ru": "Зарплатные ведомости",
      "en": "Payroll sheets",
      "tg": "Варақаҳои музди меҳнат"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-101",
    "route": "/payroll/:id",
    "title": {
      "ru": "Ведомость",
      "en": "Payroll sheet",
      "tg": "Варақа"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-102",
    "route": "/payroll/debts",
    "title": {
      "ru": "Задолженность по зарплате",
      "en": "Payroll debts",
      "tg": "Қарзи музди меҳнат"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-103",
    "route": "/payroll/advances",
    "title": {
      "ru": "Авансы по зарплате",
      "en": "Salary advances",
      "tg": "Пешпардохти музд"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-104",
    "route": "/payroll/fund",
    "title": {
      "ru": "Фонд заработной платы",
      "en": "Payroll fund",
      "tg": "Фонди музди меҳнат"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-110",
    "route": "/settings/expense-categories",
    "title": {
      "ru": "Категории расходов",
      "en": "Expense categories",
      "tg": "Категорияҳои хароҷот"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-111",
    "route": "/admin-budget",
    "title": {
      "ru": "Административный бюджет",
      "en": "Administrative budget",
      "tg": "Буҷети маъмурӣ"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-112",
    "route": "/fixed-assets",
    "title": {
      "ru": "Долгосрочные активы",
      "en": "Fixed assets",
      "tg": "Дороиҳои дарозмуддат"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-113",
    "route": "/recurring",
    "title": {
      "ru": "Регулярные платежи",
      "en": "Recurring payments",
      "tg": "Пардохтҳои мунтазам"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT",
      "CASHIER"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-114",
    "route": "/recurring/:id",
    "title": {
      "ru": "График платежа",
      "en": "Recurring schedule",
      "tg": "Ҷадвали пардохт"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-115",
    "route": "/director",
    "title": {
      "ru": "Личные средства директора",
      "en": "Director's personal funds",
      "tg": "Маблағҳои шахсии директор"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-116",
    "route": "/director/operations",
    "title": {
      "ru": "Операции директора",
      "en": "Director's operations",
      "tg": "Амалиётҳои директор"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-117",
    "route": "/settings/admin-allocation",
    "title": {
      "ru": "Распределение административных расходов",
      "en": "Overhead allocation",
      "tg": "Тақсими хароҷоти маъмурӣ"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-120",
    "route": "/catalog",
    "title": {
      "ru": "Справочник товаров",
      "en": "Product catalogue",
      "tg": "Феҳристи молҳо"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT"
    ],
    "wave": "T3",
    "anonymous": false
  },
  {
    "id": "P-121",
    "route": "/catalog/:id",
    "title": {
      "ru": "Карточка товара",
      "en": "Product",
      "tg": "Корти мол"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT"
    ],
    "wave": "T3",
    "anonymous": false
  },
  {
    "id": "P-122",
    "route": "/catalog/prices",
    "title": {
      "ru": "Анализ закупочных цен",
      "en": "Purchase price analysis",
      "tg": "Таҳлили нархи харид"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T3",
    "anonymous": false
  },
  {
    "id": "P-123",
    "route": "/catalog/merge-proposals",
    "title": {
      "ru": "Объединение дублей",
      "en": "Merge proposals",
      "tg": "Якҷоякунии такрорҳо"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT"
    ],
    "wave": "T3",
    "anonymous": false
  },
  {
    "id": "P-130",
    "route": "/reports",
    "title": {
      "ru": "Отчёты",
      "en": "Reports",
      "tg": "Ҳисоботҳо"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-131",
    "route": "/reports/:code",
    "title": {
      "ru": "Отчёт",
      "en": "Report",
      "tg": "Ҳисобот"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-132",
    "route": "/reports/exports",
    "title": {
      "ru": "Мои экспорты",
      "en": "My exports",
      "tg": "Содироти ман"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-133",
    "route": "/calendar",
    "title": {
      "ru": "Платёжный календарь",
      "en": "Payment calendar",
      "tg": "Тақвими пардохтҳо"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-134",
    "route": "/reports/expense-recognition",
    "title": {
      "ru": "Расходы: признано и оплачено",
      "en": "Expenses: recognised vs paid",
      "tg": "Хароҷот: эътирофшуда ва пардохтшуда"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-140",
    "route": "/periods",
    "title": {
      "ru": "Финансовые периоды",
      "en": "Financial periods",
      "tg": "Давраҳои молиявӣ"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-141",
    "route": "/periods/:id/close",
    "title": {
      "ru": "Закрытие периода",
      "en": "Close period",
      "tg": "Бастани давра"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-142",
    "route": "/periods/:id/reopen",
    "title": {
      "ru": "Повторное открытие периода",
      "en": "Reopen period",
      "tg": "Аз нав кушодани давра"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-143",
    "route": "/ledger",
    "title": {
      "ru": "Журнал проводок",
      "en": "Journal",
      "tg": "Журнали интиқолҳои муҳосибӣ"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-144",
    "route": "/ledger/entries/:id",
    "title": {
      "ru": "Проводка",
      "en": "Journal entry",
      "tg": "Интиқол"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-145",
    "route": "/ledger/accounts",
    "title": {
      "ru": "План счетов и обороты",
      "en": "Chart of accounts",
      "tg": "Нақшаи ҳисобҳо"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-160",
    "route": "/history-2026",
    "title": {
      "ru": "История 2026",
      "en": "2026 history",
      "tg": "Таърихи соли 2026"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-161",
    "route": "/history-2026/import/:id",
    "title": {
      "ru": "Мастер импорта",
      "en": "Import wizard",
      "tg": "Устои воридот"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-162",
    "route": "/history-2026/operations",
    "title": {
      "ru": "Операции 2026",
      "en": "2026 operations",
      "tg": "Амалиётҳои соли 2026"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-163",
    "route": "/history-2026/reconciliation",
    "title": {
      "ru": "Сверка на 31.12.2026",
      "en": "Reconciliation at 31 Dec 2026",
      "tg": "Муқоиса дар 31.12.2026"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-164",
    "route": "/history-2026/opening-source",
    "title": {
      "ru": "Источник начальных остатков 2027",
      "en": "2027 opening balance source",
      "tg": "Манбаи бақияҳои ибтидоии 2027"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-170",
    "route": "/ai/audit",
    "title": {
      "ru": "AI-аудит",
      "en": "AI audit",
      "tg": "Аудити AI"
    },
    "roles": [
      "CEO",
      "ACCOUNTANT"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-171",
    "route": "/ai/chat",
    "title": {
      "ru": "AI-чат директора",
      "en": "CEO AI chat",
      "tg": "Чати AI-и директор"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T3",
    "anonymous": false
  },
  {
    "id": "P-172",
    "route": "/ai/daily-reports",
    "title": {
      "ru": "Ежедневные AI-отчёты",
      "en": "Daily AI reports",
      "tg": "Ҳисоботи ҳаррӯзаи AI"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T3",
    "anonymous": false
  },
  {
    "id": "P-173",
    "route": "/ai/daily-reports/:date",
    "title": {
      "ru": "AI-отчёт за день",
      "en": "Daily AI report",
      "tg": "Ҳисоботи рӯзона"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T3",
    "anonymous": false
  },
  {
    "id": "P-174",
    "route": "/settings/ai",
    "title": {
      "ru": "Настройки AI",
      "en": "AI settings",
      "tg": "Танзимоти AI"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-175",
    "route": "/ai/request-log",
    "title": {
      "ru": "Журнал AI-запросов",
      "en": "AI request log",
      "tg": "Журнали дархостҳои AI"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T3",
    "anonymous": false
  },
  {
    "id": "P-180",
    "route": "/settings",
    "title": {
      "ru": "Настройки",
      "en": "Settings",
      "tg": "Танзимот"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-181",
    "route": "/settings/company",
    "title": {
      "ru": "Компания",
      "en": "Company",
      "tg": "Ширкат"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-182",
    "route": "/settings/finance",
    "title": {
      "ru": "Финансовые правила",
      "en": "Financial rules",
      "tg": "Қоидаҳои молиявӣ"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-183",
    "route": "/settings/users",
    "title": {
      "ru": "Пользователи",
      "en": "Users",
      "tg": "Корбарон"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-184",
    "route": "/settings/users/:id",
    "title": {
      "ru": "Пользователь",
      "en": "User",
      "tg": "Корбар"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-185",
    "route": "/settings/currencies",
    "title": {
      "ru": "Валюты",
      "en": "Currencies",
      "tg": "Асъорҳо"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-186",
    "route": "/audit",
    "title": {
      "ru": "Журнал аудита",
      "en": "Audit log",
      "tg": "Журнали аудит"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-187",
    "route": "/audit/security",
    "title": {
      "ru": "События безопасности",
      "en": "Security events",
      "tg": "Ҳодисаҳои амниятӣ"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-188",
    "route": "/settings/backups",
    "title": {
      "ru": "Резервные копии",
      "en": "Backups",
      "tg": "Нусхаҳои эҳтиётӣ"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-189",
    "route": "/settings/telegram",
    "title": {
      "ru": "Telegram директора",
      "en": "CEO Telegram",
      "tg": "Telegram-и директор"
    },
    "roles": [
      "CEO"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-900",
    "route": "/notifications",
    "title": {
      "ru": "Уведомления",
      "en": "Notifications",
      "tg": "Огоҳиномаҳо"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-901",
    "route": "/search",
    "title": {
      "ru": "Поиск",
      "en": "Search",
      "tg": "Ҷустуҷӯ"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-902",
    "route": "/n/:code",
    "title": {
      "ru": "Переход из уведомления",
      "en": "Notification link",
      "tg": "Гузариш аз огоҳинома"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T2",
    "anonymous": false
  },
  {
    "id": "P-903",
    "route": "/404",
    "title": {
      "ru": "Не найдено",
      "en": "Not found",
      "tg": "Ёфт нашуд"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  },
  {
    "id": "P-904",
    "route": "/error",
    "title": {
      "ru": "Ошибка",
      "en": "Error",
      "tg": "Хато"
    },
    "roles": [
      "CEO",
      "CASHIER",
      "ACCOUNTANT",
      "CHIEF_ENGINEER",
      "REQUESTER"
    ],
    "wave": "T1",
    "anonymous": false
  }
];
