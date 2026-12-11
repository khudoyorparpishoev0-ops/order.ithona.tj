"""Матрица доступа «маршрут × метод × роль», составленная независимо от кода — по docs/RBAC_MATRIX.md и разделу 10 ТЗ.

Ключ — (имя маршрута или его шаблон, МЕТОД). Значения:
  access — PUBLIC | {роль: ALLOW}; роль, не указанная в словаре, получает DENY (отказ по умолчанию);
  obj    — какой объект мира (tests/security/world.py) подставить в <uuid:pk>;
  body   — тело запроса для разрешённого вызова;
  ok     — допустимые коды успеха, если не «любой < 400».
Источник строк: RBAC_MATRIX.md §3.4 — «Проекты: создать, финансовая карточка» (только CEO), «Проекты: справочник»
(все роли читают), «Бюджеты» (только CEO), «Заказчики, договоры, этапы» (только CEO), «Поставщики: справочник»
(CEO всё; ACCOUNTANT читает и создаёт; остальные читают краткий список), разрешение превышения бюджета — только CEO;
категории расходов и матрица обязательных документов: читают все роли, изменяет только CEO (ТЗ §14, канон §4).
"""

ALLOW, DENY, PUBLIC = "allow", "deny", "public"
ROLES = ("CEO", "CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER")

ALL = {r: ALLOW for r in ROLES}
CEO_ONLY = {"CEO": ALLOW}
CEO_ACC = {"CEO": ALLOW, "ACCOUNTANT": ALLOW}

P = "api/v1/"
LINES = [{"budget_item": "MATERIALS", "amount": "1000.00"}, {"budget_item": "LABOR", "amount": "500.00"}]

MATRIX: dict[tuple[str, str], dict] = {
    ("auth-csrf", "GET"): {"access": PUBLIC},
    ("auth-login", "POST"): {"access": PUBLIC, "skip_call": True},
    ("auth-logout", "POST"): {"access": ALL},
    ("auth-me", "GET"): {"access": ALL},
    # --- Поставщики ---
    (P + "suppliers", "GET"): {"access": CEO_ACC},
    (P + "suppliers", "POST"): {"access": CEO_ACC, "body": {"name": "ООО «Новый поставщик»"}},
    (P + "suppliers/lookup", "GET"): {"access": ALL},
    (P + "suppliers/<uuid:pk>", "GET"): {"access": CEO_ACC, "obj": "supplier"},
    (P + "suppliers/<uuid:pk>", "PATCH"): {"access": CEO_ONLY, "obj": "supplier", "body": {"phone": "+992000000000"}},
    # --- Заказчики: только CEO ---
    (P + "customers", "GET"): {"access": CEO_ONLY},
    (P + "customers", "POST"): {"access": CEO_ONLY, "body": {"name": "ООО «Новый заказчик»"}},
    (P + "customers/<uuid:pk>", "GET"): {"access": CEO_ONLY, "obj": "customer"},
    (P + "customers/<uuid:pk>", "PATCH"): {"access": CEO_ONLY, "obj": "customer", "body": {"phone": "+992000000001"}},
    # --- Категории расходов и матрица обязательных документов ---
    (P + "expense-categories", "GET"): {"access": ALL},
    (P + "expense-categories", "POST"): {
        "access": CEO_ONLY,
        "body": {"code": "QA_NEW", "name": "Новая категория", "kind": "PROJECT", "budget_item": "OTHER"},
    },
    (P + "expense-categories/<uuid:pk>", "PATCH"): {
        "access": CEO_ONLY,
        "obj": "category",
        "body": {"name": "Иное имя"},
    },
    (P + "expense-categories/<uuid:pk>/required-documents", "GET"): {"access": ALL, "obj": "category"},
    (P + "expense-categories/<uuid:pk>/required-documents", "PUT"): {
        "access": CEO_ONLY,
        "obj": "category",
        "body": {"rules": [{"doc_type": "WAYBILL", "requirement": "REQUIRED", "payment_form": "ANY"}]},
    },
    # --- Проекты: всё, кроме краткого списка, только CEO ---
    (P + "projects", "GET"): {"access": CEO_ONLY},
    (P + "projects", "POST"): {"access": CEO_ONLY, "body": {"name": "Новый объект"}},
    (P + "projects/lookup", "GET"): {"access": ALL},
    (P + "projects/<uuid:pk>", "GET"): {"access": CEO_ONLY, "obj": "project"},
    (P + "projects/<uuid:pk>", "PATCH"): {"access": CEO_ONLY, "obj": "project", "body": {"description": "уточнение"}},
    (P + "projects/<uuid:pk>/activate", "POST"): {"access": CEO_ONLY, "obj": "project_planned"},
    (P + "projects/<uuid:pk>/suspend", "POST"): {"access": CEO_ONLY, "obj": "project", "body": {"reason": "пауза"}},
    (P + "projects/<uuid:pk>/resume", "POST"): {"access": CEO_ONLY, "obj": "project_suspended"},
    (P + "projects/<uuid:pk>/complete", "POST"): {"access": CEO_ONLY, "obj": "project"},
    (P + "projects/<uuid:pk>/cancel", "POST"): {"access": CEO_ONLY, "obj": "project", "body": {"reason": "отмена"}},
    (P + "projects/<uuid:pk>/contracts", "GET"): {"access": CEO_ONLY, "obj": "project"},
    (P + "projects/<uuid:pk>/contracts", "POST"): {
        "access": CEO_ONLY,
        "obj": "project",
        "body": {"number": "Д-QA-2", "amount": "5000.00"},
    },
    (P + "projects/<uuid:pk>/budgets", "GET"): {"access": CEO_ONLY, "obj": "project"},
    (P + "projects/<uuid:pk>/budgets", "POST"): {
        "access": CEO_ONLY,
        "obj": "project_planned",
        "body": {"lines": LINES},
    },
    (P + "projects/<uuid:pk>/budget-status", "GET"): {"access": CEO_ONLY, "obj": "project"},
    (P + "projects/<uuid:pk>/budget-overruns", "GET"): {"access": CEO_ONLY, "obj": "project"},
    (P + "projects/<uuid:pk>/budget-overruns", "POST"): {
        "access": CEO_ONLY,
        "obj": "project",
        "body": {"budget_item": "MATERIALS", "amount": "10.00", "reason": "срочная закупка"},
    },
    (P + "contracts/<uuid:pk>", "GET"): {"access": CEO_ONLY, "obj": "contract"},
    (P + "contracts/<uuid:pk>", "PATCH"): {"access": CEO_ONLY, "obj": "contract", "body": {"payment_terms": "50/50"}},
    (P + "contracts/<uuid:pk>/amendments", "POST"): {
        "access": CEO_ONLY,
        "obj": "contract",
        "body": {"number": "ДС-1", "new_amount": "12000.00"},
    },
    (P + "contracts/<uuid:pk>/stages", "POST"): {
        "access": CEO_ONLY,
        "obj": "contract",
        "body": {
            "name": "Аванс",
            "stage_type": "ADVANCE",
            "amount": "100.00",
            "due_condition": "AFTER_SIGNING",
            "due_days": 5,
        },
    },
    (P + "budgets/<uuid:pk>", "GET"): {"access": CEO_ONLY, "obj": "budget"},
    (P + "budgets/<uuid:pk>", "PATCH"): {"access": CEO_ONLY, "obj": "budget_draft", "body": {"lines": LINES}},
    (P + "budgets/<uuid:pk>/approve", "POST"): {"access": CEO_ONLY, "obj": "budget_draft"},
}


def access_for(entry: dict, role: str) -> str:
    acc = entry["access"]
    if isinstance(acc, dict):
        return acc.get(role, DENY)
    return acc
