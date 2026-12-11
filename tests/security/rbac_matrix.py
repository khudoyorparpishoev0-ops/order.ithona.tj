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

Казначейство (RBAC_MATRIX.md §3.2, ТЗ §8–§10, §16, §24, канон §9.1, решение №6):
  счета — CEO все; кассир — только своя касса; бухгалтер — свой подотчёт и назначенный банк (без остатка);
  главный инженер и заявитель доступа к разделу не имеют («—»);
  создание счетов, начальные остатки, сводка, резервы (по фонду валюты — раскрывают общий остаток),
  мгновенная передача 1005↔1010, решение по расхождению — только CEO;
  передача: создаёт CEO или ответственный за счёт-источник; отправку подтверждает только отправитель,
  получение — только получатель (OL-7), отменяет создатель/отправитель/CEO;
  сверка: кассир — своя касса; CEO — 1005 и домашняя касса, офисную только читает;
  обмен валют: CEO; кассир и бухгалтер — между своими счетами.
Дополнительные ключи строки:
  world   — "treasury": объекты берутся из build_treasury_world;
  body / query — могут быть функцией от мира;
  expect  — {роль: (коды)}: точные ожидаемые коды там, где объект роли виден, но действие не её (403/409);
  empty   — роли, которым по матрице раздел закрыт, а код отдаёт пустой список (расхождение D-13, низкая);
  deviation — {роль: "D-NN"}: известное расхождение кода с матрицей, тест помечается xfail с номером находки.
Пользователи и журнал входов — только CEO (RBAC_MATRIX.md §3.1); профиль, пароль, 2FA, свои сессии — все роли.
"""

ALLOW, DENY, PUBLIC = "allow", "deny", "public"
ROLES = ("CEO", "CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER")

ALL = {r: ALLOW for r in ROLES}
CEO_ONLY = {"CEO": ALLOW}
CEO_ACC = {"CEO": ALLOW, "ACCOUNTANT": ALLOW}
CEO_CASH = {"CEO": ALLOW, "CASHIER": ALLOW}
MONEY_ROLES = {"CEO": ALLOW, "CASHIER": ALLOW, "ACCOUNTANT": ALLOW}
NO_SECTION = ("CHIEF_ENGINEER", "REQUESTER")
NON_CEO = ("CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER")
D403 = {r: "D-09" for r in NON_CEO}  # CEO-only маршрут отвечает 403 вместо 404


def _office_to_bank(w):
    return {
        "from_money_account_id": str(w["office"].pk),
        "to_money_account_id": str(w["bank"].pk),
        "amount": "10.00",
        "purpose": "QA: матрица",
    }


def _fx(w):
    return {
        "from_money_account_id": str(w["office"].pk),
        "to_money_account_id": str(w["office_usd"].pk),
        "from_amount": "105.00",
        "to_amount": "10.00",
    }


def _recon(w):
    return {"money_account_id": str(w["office"].pk), "date": str(w["today"]), "actual_balance": "1.00"}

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
    # --- Профиль, пароль, 2FA, свои сессии: все роли (вызовы проверяются в test_auth_independent и тестах identity) ---
    ("auth-change-password", "POST"): {"access": ALL, "skip_call": True},
    ("auth-2fa-setup", "POST"): {"access": ALL, "skip_call": True},
    ("auth-2fa-confirm", "POST"): {"access": ALL, "skip_call": True},
    ("auth-2fa-verify", "POST"): {"access": ALL, "skip_call": True},
    ("auth-2fa-step-up", "POST"): {"access": ALL, "skip_call": True},
    ("auth-2fa-recovery-regenerate", "POST"): {"access": ALL, "skip_call": True},
    ("auth-sessions", "GET"): {"access": ALL},
    ("auth-session-terminate", "POST"): {"access": ALL, "skip_call": True},
    # --- Пользователи и журнал входов: только CEO ---
    ("users", "GET"): {"access": CEO_ONLY, "deviation": D403},
    ("users", "POST"): {
        "access": CEO_ONLY,
        "deviation": D403,
        "body": {
            "email": "new-qa@example.test",
            "role": "REQUESTER",
            "full_name": "Новый QA",
            "password": "Qa-temporary-pass-2027",
        },
    },
    ("user-detail", "GET"): {"access": CEO_ONLY, "deviation": D403, "obj": "user_requester", "world": "users"},
    ("user-action", "POST"): {
        "access": CEO_ONLY,
        "deviation": D403,
        "obj": "user_requester",
        "world": "users",
        "action": "terminate-sessions",
    },
    ("security-login-attempts", "GET"): {"access": CEO_ONLY, "deviation": D403},
    # --- Казначейство ---
    ("money-accounts", "GET"): {"access": MONEY_ROLES, "empty": NO_SECTION},
    ("money-accounts", "POST"): {
        "access": CEO_ONLY,
        "deviation": D403,
        "body": {"kind": "BANK", "name": "Банк-2 QA", "currency": "TJS"},
    },
    ("money-account", "GET"): {"access": CEO_CASH, "obj": "office", "world": "treasury"},
    ("money-account-ops", "GET"): {"access": CEO_CASH, "obj": "office", "world": "treasury"},
    ("money-account-opening", "POST"): {
        "access": CEO_ONLY,
        "deviation": D403,
        "obj": "adv",
        "world": "treasury",
        "body": lambda w: {"amount": "5.00", "date": str(w["today"])},
    },
    ("treasury-summary", "GET"): {"access": CEO_ONLY, "deviation": D403},
    ("reservations", "GET"): {"access": CEO_ONLY, "deviation": D403},
    ("transfers", "GET"): {"access": MONEY_ROLES, "empty": NO_SECTION},
    ("transfers", "POST"): {
        "access": CEO_CASH,
        "world": "treasury",
        "body": _office_to_bank,
        # бухгалтер и остальные: чужой счёт-источник для них «не существует» (404), код отвечает 403
        "deviation": {"ACCOUNTANT": "D-11", "CHIEF_ENGINEER": "D-11", "REQUESTER": "D-11"},
    },
    ("transfer-instant", "POST"): {
        "access": CEO_ONLY,
        "world": "treasury",
        "body": lambda w: {
            "from_money_account_id": str(w["home"].pk),
            "to_money_account_id": str(w["onhand"].pk),
            "amount": "1.00",
        },
    },
    ("transfer", "GET"): {"access": MONEY_ROLES, "obj": "t_created", "world": "treasury"},
    ("transfer-send", "POST"): {
        "access": {"CASHIER": ALLOW},
        "obj": "t_created",
        "world": "treasury",
        "expect": {"CEO": (403,), "ACCOUNTANT": (403,)},  # видят передачу, но отправляет только отправитель
    },
    ("transfer-confirm", "POST"): {
        "access": {"ACCOUNTANT": ALLOW},
        "obj": "t_sent",
        "world": "treasury",
        "expect": {"CEO": (403,), "CASHIER": (403,)},  # получение подтверждает только получатель (OL-7)
    },
    ("transfer-disc", "POST"): {
        "access": {"ACCOUNTANT": ALLOW},
        "obj": "t_sent",
        "world": "treasury",
        "body": {"received_amount": "150.00"},
        "expect": {"CEO": (403,), "CASHIER": (403,)},
    },
    ("transfer-resolve", "POST"): {
        "access": CEO_ONLY,
        "deviation": D403,
        "obj": "t_disc",
        "world": "treasury",
        "body": {
            "resolution": "RETURN",
            "adjustment_id": "00000000-0000-0000-0000-00000000ad10",
            "reason": "QA: разница осталась в кассе",
        },
    },
    ("transfer-cancel", "POST"): {
        "access": CEO_CASH,
        "obj": "t_created",
        "world": "treasury",
        "expect": {"ACCOUNTANT": (403,)},  # получатель видит, но не отменяет
    },
    ("cash-reconciliations", "GET"): {"access": CEO_CASH, "empty": ("ACCOUNTANT", *NO_SECTION)},
    ("cash-reconciliations", "POST"): {
        # офисную кассу сверяет кассир; CEO по матрице офисную только читает (сам сверяет 1005 и домашнюю)
        "access": {"CASHIER": ALLOW},
        "world": "treasury",
        "body": _recon,
        "deviation": {"CEO": "D-12"},
    },
    ("cash-reconciliation-preview", "GET"): {
        "access": CEO_CASH,
        "world": "treasury",
        "query": lambda w: f"?money_account_id={w['office'].pk}&date={w['today']}",
    },
    ("fx-exchanges", "GET"): {"access": MONEY_ROLES, "empty": NO_SECTION},
    ("fx-exchanges", "POST"): {"access": CEO_CASH, "world": "treasury", "body": _fx},
    ("fx-exchange-quote", "POST"): {"access": CEO_CASH, "world": "treasury", "body": _fx},
}


def access_for(entry: dict, role: str) -> str:
    acc = entry["access"]
    if isinstance(acc, dict):
        return acc.get(role, DENY)
    return acc
