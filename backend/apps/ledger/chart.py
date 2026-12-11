"""Канонический план счетов (CLAUDE.md §5, §9.1)."""

A, L, E, I, X = "ASSET", "LIABILITY", "EQUITY", "INCOME", "EXPENSE"  # noqa: E741

# (код, название, тип, конфиденциальный, денежный)
CHART = [
    ("1005", "Деньги у генерального директора", A, True, True),
    ("1010", "Домашняя касса", A, True, True),
    ("1020", "Офисная касса", A, False, True),
    ("1030", "Банковские счета", A, False, True),
    ("1040", "Деньги в пути", A, False, True),
    ("1100", "Подотчётные средства сотрудников", A, False, True),
    ("1200", "Дебиторская задолженность заказчиков", A, False, False),
    ("1210", "Авансы, выданные поставщикам", A, False, False),
    ("1220", "Авансы по зарплате, выданные сотрудникам", A, False, False),
    ("1500", "Долгосрочные активы", A, False, False),
    ("2010", "Кредиторская задолженность поставщикам", L, False, False),
    ("2020", "Авансы, полученные от заказчиков", L, False, False),
    ("2030", "Задолженность по заработной плате", L, False, False),
    ("2040", "Займы полученные — основной долг", L, False, False),
    ("2041", "Проценты по займам к уплате", L, False, False),
    ("2050", "Займы собственника (директора)", L, True, False),
    ("2060", "Расчёты с директором по личным операциям", L, True, False),
    ("2070", "Прочие обязательства", L, False, False),
    ("3010", "Личные вложения директора (капитал)", E, True, False),
    ("3020", "Накопленный финансовый результат", E, False, False),
    ("3090", "Ввод начальных остатков", E, False, False),
    ("4010", "Выручка по проектам (принятые работы)", I, False, False),
    ("4020", "Прочие доходы", I, False, False),
    ("4030", "Курсовые разницы реализованные — доход", I, False, False),
    ("4031", "Курсовые разницы нереализованные — доход", I, False, False),
    ("5010", "Себестоимость проектов", X, False, False),
    ("5020", "Производственная зарплата", X, False, False),
    ("6010", "Административные расходы", X, False, False),
    ("6020", "Зарплата офиса", X, False, False),
    ("6030", "Проценты по займам", X, False, False),
    ("6040", "Банковские комиссии и комиссии обмена", X, False, False),
    ("6050", "Курсовые разницы реализованные — расход", X, False, False),
    ("6051", "Курсовые разницы нереализованные — расход", X, False, False),
    ("6090", "Кассовые недостачи / излишки", X, False, False),
]

CONFIDENTIAL_CODES = frozenset(c for c, _, _, conf, _ in CHART if conf)
MONEY_CODES = frozenset(c for c, _, _, _, money in CHART if money)

# Обязательные аналитики (docs/FINANCIAL_MODEL.md п. 2.3)
REQUIRED_ANALYTICS = {
    "1005": ("money_account_id",), "1010": ("money_account_id",), "1020": ("money_account_id",),
    "1030": ("money_account_id",), "1040": ("money_account_id",),
    "1100": ("money_account_id", "employee_id"),
    "1220": ("employee_id",), "2030": ("employee_id",),
    "1200": ("counterparty_id", "project_id"), "2020": ("counterparty_id", "project_id"),
    "1210": ("counterparty_id",), "2010": ("counterparty_id",),
    "2040": ("loan_id",), "2041": ("loan_id",), "6030": ("loan_id",),
    "4010": ("project_id", "counterparty_id"),
    "5010": ("project_id", "budget_item"), "5020": ("project_id", "budget_item"),
    "6010": ("expense_category_id",), "6020": ("expense_category_id",), "1500": ("expense_category_id",),
}

BUDGET_ITEMS = frozenset(
    {"LABOR", "EQUIPMENT", "MATERIALS", "INSTALLATION", "SUBCONTRACTORS", "TRANSPORT", "MEALS", "TRAVEL",
     "EQUIPMENT_RENTAL", "OTHER"}
)


def seed_chart(company_id) -> int:
    """Идемпотентно создаёт план счетов компании. Возвращает число созданных счетов."""
    from .models import Account

    existing = set(Account.unscoped.filter(company_id=company_id).values_list("code", flat=True))
    new = [
        Account(company_id=company_id, code=code, name=name, type=typ, is_confidential=conf, is_money=money)
        for code, name, typ, conf, money in CHART
        if code not in existing
    ]
    Account.unscoped.bulk_create(new)
    return len(new)


def seed_chart_on_company_created(sender, instance, created, **kwargs):
    if created:
        seed_chart(instance.pk)
