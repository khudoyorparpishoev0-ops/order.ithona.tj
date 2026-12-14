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
  world "flow" — ленивый мир tests/security/flow_world.py (заявки, подотчёт, документы, корректировки, периоды);
  path    — функция мира → путь после /api/v1/ (маршруты с несколькими идентификаторами и объектами из "flow");
  body_for — тело как функция (мир, роль); multipart — загрузка файла; access {} — действие не разрешено никому;
  deviation — {роль: "D-NN"}: известное расхождение кода с матрицей, тест помечается xfail с номером находки.
Пользователи и журнал входов — только CEO (RBAC_MATRIX.md §3.1); профиль, пароль, 2FA, свои сессии — все роли.
Зарплата, кредиторка, книга, аудит, отчёты, уведомления (добавлено 12.12.2026, RBAC_MATRIX.md §3.1, §3.4, §3.5):
  сотрудники и ставки — CEO всё, бухгалтер читает, главный инженер читает список без ставок; табели — создаёт и
  изменяет главный инженер, CEO «✔», бухгалтер читает переданные; ведомости — бухгалтер и CEO; авансы по зарплате —
  только CEO (строгий вариант); кредиторка — CEO и бухгалтер; журнал проводок, план счетов, оборотная ведомость,
  журнал аудита, валюты, резервные копии, история входов — только CEO; отчёты — по коду (здесь cash-flow: только CEO);
  уведомления — каждый получатель свои.
  Строки с _UNKNOWN: объекта в мире нет (приёмка payroll/payables — отдельная задача), проверяется только то,
  что по неизвестному идентификатору никто не получает данных; объектный доступ этими строками НЕ проверен.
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
PR = P + "payment-requests"
PR1 = PR + "/<uuid:pk>"
SEEN_NO = (403, 404, 409, 422)  # действие не для этой роли: «не существует» либо отказ по состоянию/праву


def _req(obj, command, verify=False):
    def path(w):
        rid = w[obj]
        if verify:
            w.f.verify(rid, w["doc"])
        return f"payment-requests/{rid}/{command}"

    return path


def _doc(command):
    return lambda w: f"payment-requests/{w['req_doc']}/documents/{w['doc']}/{command}"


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
    (P + "projects/<uuid:pk>/finance", "GET"): {"access": CEO_ONLY, "obj": "project"},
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
    ("users", "GET"): {"access": CEO_ONLY},
    ("users", "POST"): {
        "access": CEO_ONLY,
        "body": {
            "email": "new-qa@example.test",
            "role": "REQUESTER",
            "full_name": "Новый QA",
            "password": "Qa-temporary-pass-2027",
        },
    },
    ("user-detail", "GET"): {"access": CEO_ONLY, "obj": "user_requester", "world": "users"},
    ("user-action", "POST"): {
        "access": CEO_ONLY,
        "obj": "user_requester",
        "world": "users",
        "action": "terminate-sessions",
    },
    ("security-login-attempts", "GET"): {"access": CEO_ONLY},
    # --- Казначейство ---
    ("money-accounts", "GET"): {"access": MONEY_ROLES},
    ("money-accounts", "POST"): {
        "access": CEO_ONLY,
        "body": {"kind": "BANK", "name": "Банк-2 QA", "currency": "TJS"},
    },
    ("money-account", "GET"): {"access": CEO_CASH, "obj": "office", "world": "treasury"},
    ("money-account-ops", "GET"): {"access": CEO_CASH, "obj": "office", "world": "treasury"},
    ("money-account-opening", "POST"): {
        "access": CEO_ONLY,
        "obj": "adv",
        "world": "treasury",
        "body": lambda w: {"amount": "5.00", "date": str(w["today"])},
    },
    ("treasury-summary", "GET"): {"access": CEO_ONLY},
    ("reservations", "GET"): {"access": CEO_ONLY},
    ("transfers", "GET"): {"access": MONEY_ROLES},
    ("transfers", "POST"): {
        "access": CEO_CASH,
        "world": "treasury",
        "body": _office_to_bank,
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
        # решение по расхождению проводится только утверждённой корректировкой (/adjustments, строка
        # adjustment-approve); прямой вызов с произвольным adjustment_id отклоняется и для директора
        "access": {},
        "expect": {"CEO": (404, 409, 422)},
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
    ("cash-reconciliations", "GET"): {"access": CEO_CASH},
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
    ("fx-exchanges", "GET"): {"access": MONEY_ROLES},
    ("fx-exchanges", "POST"): {"access": CEO_CASH, "world": "treasury", "body": _fx},
    ("fx-exchange-quote", "POST"): {"access": CEO_CASH, "world": "treasury", "body": _fx},
    # ======================= Заявки (RBAC_MATRIX §3.3, ТЗ §11; мир "flow": заявка создана бухгалтером) ============
    (PR, "GET"): {"access": ALL},
    (PR, "POST"): {
        # создают CEO, бухгалтер, заявитель; кассир — «—»; главный инженер — только «при разрешении»
        # (механизма разрешения нет → строгий вариант: отказ)
        "access": {"CEO": ALLOW, "ACCOUNTANT": ALLOW, "REQUESTER": ALLOW},
        "world": "flow",
        "body": lambda w: {"purpose": "QA: матрица", "expense_category_id": w["category"]["id"],
                           "requested_amount": "10.00"},
        "deviation": {"CHIEF_ENGINEER": "D-20"},  # D-19 исправлена: кассиру 404
    },
    (PR1, "GET"): {"access": MONEY_ROLES, "world": "flow", "path": lambda w: f"payment-requests/{w['req_approved']}"},
    (PR1, "PATCH"): {
        # черновик правит автор; директор чужой черновик не переписывает (возвращает на доработку)
        "access": {"ACCOUNTANT": ALLOW}, "expect": {"CEO": SEEN_NO}, "world": "flow",
        "path": lambda w: f"payment-requests/{w['req_draft']}",
        "body": {"purpose": "QA: уточнение"},
    },
    # отправляет и отзывает автор; для директора чужой черновик/отзыв — не его действие
    (PR1 + "/submit", "POST"): {
        "access": {"ACCOUNTANT": ALLOW}, "expect": {"CEO": SEEN_NO}, "world": "flow",
        "path": _req("req_draft", "submit"),
    },
    (PR1 + "/withdraw", "POST"): {
        "access": {"ACCOUNTANT": ALLOW}, "expect": {"CEO": SEEN_NO}, "world": "flow",
        "path": _req("req_submitted", "withdraw"),
    },
    (PR1 + "/return", "POST"): {
        "access": CEO_ONLY, "world": "flow", "path": _req("req_submitted", "return"), "body": {"comment": "доработать"},
    },
    (PR1 + "/reject", "POST"): {
        "access": CEO_ONLY, "world": "flow", "path": _req("req_submitted", "reject"), "body": {"reason": "не нужно"},
    },
    (PR1 + "/cancel", "POST"): {
        # отмена утверждённой заявки — решение директора; автор/плательщик её видят, но не отменяют
        "access": CEO_ONLY, "world": "flow", "path": _req("req_approved", "cancel"), "body": {"reason": "отмена"},
        "expect": {"ACCOUNTANT": SEEN_NO, "CASHIER": SEEN_NO},
    },
    (PR1 + "/approve", "POST"): {"access": CEO_ONLY, "world": "flow", "path": _req("req_submitted", "approve")},
    (PR1 + "/approve-additional", "POST"): {
        "access": CEO_ONLY, "world": "flow", "path": _req("req_additional", "approve-additional"),
        "body": {"new_amount": "350.00", "comment": "согласовано"},
        "expect": {"ACCOUNTANT": SEEN_NO, "CASHIER": SEEN_NO},
    },
    (PR1 + "/decline-additional", "POST"): {
        "access": CEO_ONLY, "world": "flow", "path": _req("req_additional", "decline-additional"),
        "body": {"reason": "нет"}, "expect": {"ACCOUNTANT": SEEN_NO, "CASHIER": SEEN_NO},
    },
    (PR1 + "/request-additional-approval", "POST"): {
        # просит бухгалтер по своим и назначенным заявкам (или CEO)
        "access": CEO_ACC, "world": "flow", "path": _req("req_approved", "request-additional-approval"),
        "body": {"new_amount": "350.00", "reason": "QA: подорожало"}, "expect": {"CASHIER": SEEN_NO},
    },
    (PR1 + "/assign", "POST"): {
        "access": CEO_ONLY, "world": "flow", "path": _req("req_approved", "assign"),
        "body": lambda w: {"responsible_id": str(w["user_accountant"].pk)},
        "expect": {"ACCOUNTANT": SEEN_NO, "CASHIER": SEEN_NO},
    },
    (PR1 + "/close", "POST"): {
        # лимит самостоятельного закрытия = 0 (решение №7): бухгалтер видит заявку, но закрыть не может
        "access": CEO_ONLY, "world": "flow", "path": _req("req_doc", "close", verify=True),
        "expect": {"ACCOUNTANT": SEEN_NO, "CASHIER": SEEN_NO},
    },
    (PR1 + "/reopen", "POST"): {
        "access": CEO_ONLY, "world": "flow", "path": _req("req_closed", "reopen"), "body": {"reason": "ошибка"},
        "expect": {"ACCOUNTANT": SEEN_NO, "CASHIER": SEEN_NO},
    },
    (PR1 + "/submit-for-verification", "POST"): {
        # передаёт на проверку тот, кто собирал документы по заявке: бухгалтер, кассир по своим оплатам, CEO
        "access": MONEY_ROLES, "world": "flow", "path": _req("req_doc", "submit-for-verification"),
    },
    (PR1 + "/close-check", "GET"): {
        "access": CEO_ACC, "world": "flow", "path": _req("req_doc", "close-check"), "expect": {"CASHIER": SEEN_NO},
    },
    (PR1 + "/print", "GET"): {"access": MONEY_ROLES, "world": "flow", "path": _req("req_approved", "print")},
    (PR1 + "/payments", "GET"): {"access": MONEY_ROLES, "world": "flow", "path": _req("req_paid", "payments")},
    (PR1 + "/payments", "POST"): {
        # из офисной кассы платят CEO и кассир; бухгалтеру чужая касса «не существует»
        "access": CEO_CASH, "world": "flow", "path": _req("req_approved", "payments"),
        "body": lambda w: {"source_money_account_id": str(w["office"].pk), "amount": "50.00"},
    },
    (PR1 + "/supplier-refunds", "GET"): {
        "access": MONEY_ROLES, "world": "flow", "path": _req("req_paid", "supplier-refunds"),
    },
    (PR1 + "/supplier-refunds", "POST"): {
        "access": CEO_CASH, "world": "flow", "path": _req("req_paid", "supplier-refunds"),
        "body": lambda w: {"money_account_id": str(w["office"].pk), "amount": "20.00"},
    },
    (PR1 + "/documents", "GET"): {"access": MONEY_ROLES, "world": "flow", "path": _req("req_doc", "documents")},
    (PR1 + "/documents", "POST"): {
        "access": MONEY_ROLES, "world": "flow", "path": _req("req_paid", "documents"),
        "body_for": lambda w, role: {"file_ids": [w["file_" + role]], "doc_type": "WAYBILL", "number": "М-1",
                                     "document_date": str(w["today"]), "amount": "100.00",
                                     "received_on": str(w["today"]), "confirms_receipt": True},
    },
    (PR1 + "/documents/<uuid:doc_id>/verify", "POST"): {
        # проверяют CEO и бухгалтер по своим и назначенным (здесь оплату делал кассир, не сам бухгалтер)
        "access": CEO_ACC, "world": "flow", "path": _doc("verify"),
        "body": {"result": "VERIFIED"}, "expect": {"CASHIER": SEEN_NO},
    },
    (PR1 + "/documents/<uuid:doc_id>/reject", "POST"): {
        "access": CEO_ACC, "world": "flow", "path": _doc("reject"),
        "body": {"reason": "не тот документ"}, "expect": {"CASHIER": SEEN_NO},
    },
    (PR1 + "/expense-recognitions", "GET"): {
        "access": CEO_ACC, "world": "flow", "path": _req("req_doc", "expense-recognitions"),
        "expect": {"CASHIER": SEEN_NO}, "deviation": {"CASHIER": "D-25"},
    },
    (PR1 + "/corrections", "POST"): {
        # запрос исправления операции заявки: CEO; кассир и бухгалтер — только по собственным операциям
        # (оплату мира проводил кассир); утверждает и проводит только директор (строка adjustment-approve)
        "access": CEO_CASH, "world": "flow", "path": _req("req_paid", "corrections"),
        "body": lambda w: {"kind": "PAYMENT", "operation_id": w["payment_id"], "reason": "QA: ошибочная оплата"},
        "expect": {"ACCOUNTANT": SEEN_NO + (201,)},
    },
    # ======================= Подотчёт (§3.3: CEO все; кассир — выдачи/возвраты своей кассы; бухгалтер — свои) ======
    # RBAC_MATRIX.md §3.3: подотчёт «Ч только свой» / «П свой» и у инженера, и у заявителя — раздел им открыт
    # (вердикт AGENT-05 13.12.2026 по возражению AGENT-03; было ошибочно NO_SECTION / D-23). Что чужие строки
    # не видны, проверяет test_accountable_only_own_rows.py.
    (P + "accountable/balances", "GET"): {"access": ALL},
    (P + "accountable/employees/<uuid:pk>", "GET"): {
        "access": CEO_ACC, "world": "flow", "path": lambda w: f"accountable/employees/{w['user_accountant'].pk}",
    },
    (P + "accountable/issues", "GET"): {"access": ALL},  # только свои строки — test_accountable_only_own_rows.py
    (P + "accountable/issues", "POST"): {
        "access": CEO_CASH, "world": "flow",
        "body": lambda w: {"payment_request_id": w["req_approved"], "from_account_id": str(w["office"].pk),
                           "amount": "100.00"},
    },
    (P + "accountable/issues/<uuid:pk>/send", "POST"): {
        # выдача уже отправлена той же командой: повтор отправителем идемпотентен, остальные участники — отказ
        "access": {"CASHIER": ALLOW}, "world": "flow", "path": lambda w: f"accountable/issues/{w['issue_sent']}/send",
        "expect": {"CEO": SEEN_NO + (200,), "ACCOUNTANT": SEEN_NO + (200,)},  # 200 — повтор без изменений
    },
    (P + "accountable/issues/<uuid:pk>/cancel", "POST"): {
        "access": {}, "world": "flow", "path": lambda w: f"accountable/issues/{w['issue_sent']}/cancel",
        "expect": {"CEO": SEEN_NO, "CASHIER": SEEN_NO, "ACCOUNTANT": SEEN_NO},  # отправленная не отменяется
    },
    (P + "accountable/issues/<uuid:pk>/confirm-receipt", "POST"): {
        "access": {"ACCOUNTANT": ALLOW}, "world": "flow",
        "path": lambda w: f"accountable/issues/{w['issue_sent']}/confirm-receipt",
        "expect": {"CEO": SEEN_NO, "CASHIER": SEEN_NO},  # получение подтверждает только получатель (OL-7)
    },
    (P + "accountable/returns", "GET"): {"access": ALL},  # только свои строки — test_accountable_only_own_rows.py
    (P + "accountable/returns", "POST"): {
        "access": {"ACCOUNTANT": ALLOW}, "world": "flow",
        "body": lambda w: (w["issue_received"], {"payment_request_id": w["req_approved"], "amount": "50.00"})[1],
        "expect": {"CEO": SEEN_NO + (201,), "CASHIER": SEEN_NO},  # возвращает держатель подотчёта
    },
    (P + "accountable/returns/<uuid:pk>/confirm-receipt", "POST"): {
        "access": {"CASHIER": ALLOW}, "world": "flow",
        "path": lambda w: f"accountable/returns/{w['return_sent']}/confirm-receipt",
        "expect": {"CEO": SEEN_NO, "ACCOUNTANT": SEEN_NO},
    },
    # ======================= Корректировки (§3.3: запрос — CEO, кассир по своей кассе, бухгалтер по своим) ========
    ("adjustments", "GET"): {"access": MONEY_ROLES},  # D-23 устранён (AGENT-02): 404 для NO_SECTION
    ("adjustments", "POST"): {
        "access": MONEY_ROLES, "world": "flow",  # передача с расхождением: кассир — отправитель, бухгалтер — получатель
        "body": lambda w: {"target_type": "transfer", "target_id": str(w["t_disc"].pk), "reason": "QA: расхождение",
                           "corrected_data": {"resolution": "RETURN"}},
    },
    ("adjustment", "GET"): {
        "access": CEO_CASH, "world": "flow", "path": lambda w: f"adjustments/{w['adjustment']}",
        "expect": {"ACCOUNTANT": (200, 404)},  # участник передачи, но не автор запроса: матрица не уточняет
    },
    ("adjustment-approve", "POST"): {
        "access": CEO_ONLY, "world": "flow", "path": lambda w: f"adjustments/{w['adjustment']}/approve",
    },
    ("adjustment-reject", "POST"): {
        "access": CEO_ONLY, "world": "flow", "path": lambda w: f"adjustments/{w['adjustment']}/reject",
        "body": {"reason": "не согласен"},
    },
    # ======================= Настройки компании, периоды, история (§3.1, §3.5: только CEO) =========================
    ("settings-company", "GET"): {"access": CEO_ONLY},
    ("settings-company", "PATCH"): {"access": CEO_ONLY, "body": {"accountant_self_close_limit": "100.00"}},
    ("periods", "GET"): {"access": CEO_ONLY},
    ("period-close-check", "GET"): {"access": CEO_ONLY, "query": "?type=MONTH&start=2026-10-01"},
    ("period-close", "POST"): {"access": CEO_ONLY, "body": {"type": "MONTH", "start": "2026-10-01"}},
    ("period-reopen", "POST"): {
        "access": CEO_ONLY, "world": "flow", "path": lambda w: f"periods/{w['period_closed']}/reopen",
        "body": {"reason": "QA: исправление"},
    },
    ("opening-source", "GET"): {"access": CEO_ONLY},
    ("history-summary", "GET"): {"access": CEO_ONLY},
    ("history-provisional-balances", "GET"): {"access": CEO_ONLY},
    ("history-reconciliation", "GET"): {"access": CEO_ONLY},
    ("history-reconciliation", "PUT"): {
        "access": {}, "expect": {"CEO": (200, 400, 409, 422)}, "body": {"items": []},
    },
    # замена источника остатков и утверждение сверки: содержательно — tests/acceptance/test_opening_source.py;
    # здесь проверяется только, что для не-CEO маршрута нет, а CEO доходит до проверки данных
    ("switch-opening-source", "POST"): {
        "access": {}, "expect": {"CEO": (400, 409, 422)},
        "body": {"import_batch_id": "00000000-0000-0000-0000-0000000000b1", "reason": "QA", "backup_reference": "нет"},
    },
    ("history-reconciliation-approve", "POST"): {
        "access": {}, "expect": {"CEO": (200, 400, 409, 422)}, "body": {"reason": "QA"},
    },
    # ======================= Импорт истории 2026 (A5-04, только CEO; содержательно — apps/importer/tests) =========
    ("import-batches", "GET"): {"access": CEO_ONLY},
    ("import-batches", "POST"): {"access": {}, "expect": {"CEO": (400, 422)}, "body": {}},
    ("import-batch", "GET"): {"access": {}, "expect": {"CEO": (404,)},
                              "path": lambda w: "import-batches/00000000-0000-7000-8000-0000000000b2"},
    ("import-batch-attachments", "POST"): {
        "access": {}, "expect": {"CEO": (400, 404)}, "body": {},
        "path": lambda w: "import-batches/00000000-0000-7000-8000-0000000000b2/attachments"},
    ("import-batch-confirm", "POST"): {
        "access": {}, "expect": {"CEO": (400, 403, 404)}, "body": {},
        "path": lambda w: "import-batches/00000000-0000-7000-8000-0000000000b2/confirm"},
    ("import-batch-cancel", "POST"): {
        "access": {}, "expect": {"CEO": (404,)},
        "path": lambda w: "import-batches/00000000-0000-7000-8000-0000000000b2/cancel"},
    # ======================= Документы: файлы (§3.3; подробно — acceptance/test_requests_confidentiality.py) =======
    (P + "documents/files", "GET"): {
        "access": CEO_ACC, "world": "flow",
        "query": lambda w: f"?owner_type=payment_request&owner_id={w['req_doc']}",
        "expect": {"CASHIER": (200, 404)},  # кассир: «свои операции» — он платил по этой заявке
        # D-23 устранён (AGENT-01): роль, не видящая объект-владелец (чужая заявка), получает 404, не пустой список
    },
    (P + "documents/files", "POST"): {"access": ALL, "multipart": True},
    (P + "documents/files/<uuid:file_id>", "GET"): {
        "access": CEO_ACC, "world": "flow", "path": lambda w: f"documents/files/{w['file']}",
        "expect": {"CASHIER": (200, 404)},
    },
    (P + "documents/files/<uuid:file_id>", "DELETE"): {
        # «Документы: удалить — никто»: файл, привязанный к документу заявки, не удаляется
        "access": {}, "world": "flow", "path": lambda w: f"documents/files/{w['file']}",
        "expect": {"CEO": SEEN_NO, "ACCOUNTANT": SEEN_NO, "CASHIER": SEEN_NO},
        # D-24 исправлена: файл документа не удаляется ни директором, ни бухгалтером
    },
    (P + "documents/files/<uuid:file_id>/content", "GET"): {
        "access": CEO_ACC, "world": "flow", "path": lambda w: f"documents/files/{w['file']}/content",
        "expect": {"CASHIER": (200, 404)},
    },
    (P + "documents/files/<uuid:file_id>/link", "POST"): {
        "access": CEO_ACC, "world": "flow", "path": lambda w: f"documents/files/{w['file']}/link",
        "expect": {"CASHIER": (200, 201, 404)},
    },
    (P + "documents/download/<str:token>", "GET"): {
        # одноразовая ссылка персональна: работает только у того, кому выдана (бухгалтеру), даже CEO — 404
        "access": {"ACCOUNTANT": ALLOW}, "world": "flow", "path": lambda w: f"documents/download/{w['link_token']}",
    },
    # ======================= Поступления, приёмка, дебиторка (§3.4, решение №3: только CEO) =======================
    (P + "customer-receipts", "GET"): {"access": CEO_ONLY},
    (P + "customer-receipts", "POST"): {
        "access": CEO_ONLY, "world": "flow",
        "body": lambda w: {"contract_id": w["contract_id"], "kind": "ADVANCE", "amount": "100.00",
                           "money_account_id": str(w["onhand"].pk)},
    },
    (P + "customer-receipts/<uuid:pk>", "GET"): {
        "access": CEO_ONLY, "world": "flow", "path": lambda w: f"customer-receipts/{w['receipt']}",
    },
    (P + "work-acceptances", "GET"): {"access": CEO_ONLY},
    (P + "work-acceptances", "POST"): {
        "access": CEO_ONLY, "world": "flow", "body": lambda w: {"contract_id": w["contract_id"], "amount": "100.00"},
    },
    (P + "work-acceptances/<uuid:pk>", "GET"): {
        "access": CEO_ONLY, "world": "flow", "path": lambda w: f"work-acceptances/{w['acceptance']}",
    },
    (P + "customer-refunds", "POST"): {
        "access": CEO_ONLY, "world": "flow",
        "body": lambda w: (w["receipt"], {"contract_id": w["contract_id"], "amount": "50.00", "reason": "QA: возврат",
                                          "money_account_id": str(w["onhand"].pk)})[1],
    },
    (P + "receivables", "GET"): {"access": CEO_ONLY},
    # ======================= Казначейство: дополнения ==============================================================
    ("money-account", "PATCH"): {
        "access": CEO_ONLY, "obj": "office", "world": "treasury", "body": {"name": "Касса QA-2"},
    },
    ("money-account-deactivate", "POST"): {"access": CEO_ONLY, "obj": "adv", "world": "treasury"},
    ("money-account-activate", "POST"): {
        "access": CEO_ONLY, "world": "flow", "path": lambda w: f"money-accounts/{w['acc_inactive']}/activate",
    },
    ("cash-reconciliation-explain", "POST"): {
        # объяснение расхождения даёт тот, кто сверял (кассир своей кассы)
        "access": {"CASHIER": ALLOW}, "world": "flow",
        "path": lambda w: f"cash-reconciliations/{w['recon_disc']}/explain", "body": {"explanation": "QA: пересчёт"},
        "expect": {"CEO": SEEN_NO + (200, 201)},
    },
    ("cash-reconciliation-adjustment", "POST"): {
        "access": CEO_CASH, "world": "flow",
        "path": lambda w: f"cash-reconciliations/{w['recon_disc']}/request-adjustment",
        "body": {"explanation": "QA: недостача"},
    },
    # курсы: читают все; ручной ввод и загрузка НБТ — только CEO (RBAC_MATRIX п. 9 примечаний)
    ("fx-rates", "GET"): {"access": ALL},  # курсы — общедоступные справочные данные, конфиденциального в них нет
    ("fx-rates", "POST"): {
        "access": CEO_ONLY, "body": {"currency": "USD", "rate": "10.90000000", "date": "2026-12-01"},
    },
    ("fx-rates-sync", "POST"): {"access": {}, "expect": {"CEO": (200, 201, 409, 422, 502, 503)},
                                "body": {"date": "2026-12-01"}},
    ("fx-revaluations", "GET"): {"access": CEO_ONLY},
    ("fx-revaluations", "POST"): {
        "access": {}, "expect": {"CEO": (200, 201, 409, 422)}, "body": {"date": "2026-11-30"},
    },
    ("fx-revaluation-preview", "GET"): {"access": {}, "expect": {"CEO": (200, 409, 422)}, "query": "?date=2026-11-30"},
}


_UNKNOWN = "00000000-0000-7000-8000-00000000dead"
_NOBODY = {"access": {}, "expect": {r: (404,) for r in ROLES}}
_CMD = (200, 201, 400, 409, 422)  # роль допущена, тело запроса намеренно неполное
_ENG = {"CHIEF_ENGINEER": ALLOW}
_SHEET_STAFF = {"CEO": _CMD, "ACCOUNTANT": _CMD}


def _unknown(template, **extra):
    # Несуществующий объект: 404 для всех ролей. Команда с неполным телом у допущенной роли может
    # ответить 400 раньше поиска объекта — это не раскрывает существование (ответ одинаков для любого id).
    # Недопущенная роль получает 404 раньше разбора тела (roles_or_404), это проверяет отдельная строка роли.
    if "body" in extra:
        return {"access": {}, "expect": {r: (400, 404) for r in ROLES},
                "path": lambda w: template.format(u=_UNKNOWN), **extra}
    return {**_NOBODY, "path": lambda w: template.format(u=_UNKNOWN), **extra}


MATRIX.update({
    # --- payroll ---
    ("api/v1/employees", "GET"): {"access": {"CEO": ALLOW, "ACCOUNTANT": ALLOW, "CHIEF_ENGINEER": ALLOW}},
    ("api/v1/employees", "POST"): {"access": {}, "expect": {"CEO": _CMD}, "body": {}},
    ("api/v1/employees/<uuid:pk>", "GET"): _unknown("employees/{u}"),
    ("api/v1/employees/<uuid:pk>", "PATCH"): _unknown("employees/{u}", body={}),
    ("api/v1/employees/<uuid:pk>/rates", "GET"): _unknown("employees/{u}/rates"),
    ("api/v1/employees/<uuid:pk>/rates", "POST"): _unknown("employees/{u}/rates", body={}),
    ("api/v1/timesheets", "GET"): {"access": {"CEO": ALLOW, "ACCOUNTANT": ALLOW, "CHIEF_ENGINEER": ALLOW}},
    # матрица: CEO «✔» по табелям; код создание и импорт директору не даёт — D-27
    ("api/v1/timesheets", "POST"): {
        "access": {"CEO": ALLOW}, "expect": {"CHIEF_ENGINEER": _CMD}, "body": {}, "deviation": {"CEO": "D-27"},
    },
    ("api/v1/timesheets/import", "POST"): {  # импорт принимает только multipart: JSON-тело даёт 415
        "access": {"CEO": ALLOW}, "expect": {"CHIEF_ENGINEER": _CMD + (415,)}, "body": {}, "deviation": {"CEO": "D-27"},
    },
    ("api/v1/timesheets/import-template", "GET"): {"access": {"CEO": ALLOW, **_ENG}, "deviation": {"CEO": "D-27"}},
    ("api/v1/timesheets/<uuid:pk>", "GET"): _unknown("timesheets/{u}"),
    ("api/v1/timesheets/<uuid:pk>", "PATCH"): _unknown("timesheets/{u}", body={}),
    ("api/v1/timesheets/<uuid:pk>/submit", "POST"): _unknown("timesheets/{u}/submit", body={}),
    ("api/v1/timesheets/<uuid:pk>/return", "POST"): _unknown("timesheets/{u}/return", body={}),
    ("api/v1/timesheets/<uuid:pk>/accept", "POST"): _unknown("timesheets/{u}/accept", body={}),
    ("api/v1/payroll-sheets", "GET"): {"access": CEO_ACC},
    ("api/v1/payroll-sheets", "POST"): {"access": {}, "expect": _SHEET_STAFF, "body": {}},
    ("api/v1/payroll-sheets/<uuid:pk>", "GET"): _unknown("payroll-sheets/{u}"),
    ("api/v1/payroll-sheets/<uuid:pk>/lines/<uuid:line_id>", "PATCH"): _unknown(
        "payroll-sheets/{u}/lines/{u}", body={}),
    ("api/v1/payroll-sheets/<uuid:pk>/submit", "POST"): _unknown("payroll-sheets/{u}/submit", body={}),
    ("api/v1/payroll-sheets/<uuid:pk>/approve", "POST"): _unknown("payroll-sheets/{u}/approve", body={}),
    ("api/v1/payroll-sheets/<uuid:pk>/return", "POST"): _unknown("payroll-sheets/{u}/return", body={}),
    ("api/v1/payroll-sheets/<uuid:pk>/payouts", "POST"): _unknown("payroll-sheets/{u}/payouts", body={}),
    ("api/v1/payroll-sheets/<uuid:pk>/corrections", "POST"): _unknown("payroll-sheets/{u}/corrections", body={}),
    ("api/v1/payroll/debts", "GET"): {"access": CEO_ACC},
    ("api/v1/salary-advances", "GET"): {"access": CEO_ONLY},
    ("api/v1/salary-advances", "POST"): {"access": {}, "expect": {"CEO": _CMD}, "body": {}},
    # --- payables ---
    ("api/v1/payables", "GET"): {"access": CEO_ACC},
    ("api/v1/payables/invoices", "GET"): {"access": CEO_ACC},
    ("api/v1/payables/suppliers/<uuid:pk>", "GET"): _unknown("payables/suppliers/{u}"),
    # --- главная книга (чтение), аудит, служебное: только CEO ---
    ("journal-entries", "GET"): {"access": CEO_ONLY},
    ("journal-entry", "GET"): _unknown("journal-entries/{u}"),
    ("chart-of-accounts", "GET"): {"access": CEO_ONLY},
    ("trial-balance", "GET"): {"access": {}, "expect": {"CEO": (200, 400, 422)}},
    ("audit-events", "GET"): {"access": CEO_ONLY},
    ("audit-integrity", "GET"): {"access": CEO_ONLY},
    ("backups-status", "GET"): {"access": CEO_ONLY},
    ("currencies", "GET"): {"access": CEO_ONLY},
    ("user-login-attempts", "GET"): {"access": CEO_ONLY, "obj": "user_requester", "world": "users"},
    # --- уведомления: каждый видит свои ---
    ("notifications", "GET"): {"access": ALL},
    ("notifications-unread-count", "GET"): {"access": ALL},
    ("notifications-read-all", "POST"): {"access": ALL, "body": {}},
    ("notification-read", "POST"): _unknown("notifications/{u}/read", body={}),
    # --- отчёты: каталог у каждой роли свой; Cash Flow (гриф «К») — только CEO, включая расшифровку и экспорт ---
    ("reports", "GET"): {"access": ALL},
    ("report", "GET"): {"access": {}, "expect": {"CEO": (200, 400, 422)}, "path": lambda w: "reports/cash-flow"},
    ("report-drilldown", "GET"): {
        "access": {}, "expect": {"CEO": (200, 400, 404, 422)}, "path": lambda w: "reports/cash-flow/drilldown",
    },
    ("report-export", "POST"): {
        "access": {}, "expect": {"CEO": (200, 400, 403, 422)}, "path": lambda w: "reports/cash-flow/exports",
        "body": {"format": "XLSX"},
    },
})


def access_for(entry: dict, role: str) -> str:
    acc = entry["access"]
    if isinstance(acc, dict):
        return acc.get(role, DENY)
    return acc


_ALL_ROLES_ALLOW = {r: ALLOW for r in ROLES}
MATRIX.update({
    # --- loans: только CEO (docs/RBAC_MATRIX.md §6c), остальным 404 как несуществующий раздел ---
    # A3-09 director (личные взаиморасчёты директора) — только CEO, остальным 404 (OL-5)
    ("api/v1/director/summary", "GET"): {"access": {"CEO": ALLOW}},
    ("api/v1/director/operations", "GET"): {"access": {"CEO": ALLOW}},
    ("api/v1/director/contributions", "POST"): {"access": {}, "expect": {"CEO": _CMD}, "body": {}},
    ("api/v1/director/contribution-returns", "POST"): {"access": {}, "expect": {"CEO": _CMD}, "body": {}},
    ("api/v1/director/personal-expenses", "POST"): {"access": {}, "expect": {"CEO": _CMD}, "body": {}},
    ("api/v1/director/repayments-to-company", "POST"): {"access": {}, "expect": {"CEO": _CMD}, "body": {}},
    ("api/v1/director/settlements-to-director", "POST"): {"access": {}, "expect": {"CEO": _CMD}, "body": {}},
    ("api/v1/director/owner-loans", "POST"): {"access": {}, "expect": {"CEO": _CMD}, "body": {}},
    ("api/v1/director/owner-loan-repayments", "POST"): {"access": {}, "expect": {"CEO": _CMD}, "body": {}},
    ("api/v1/director/salary-accruals", "POST"): {"access": {}, "expect": {"CEO": _CMD}, "body": {}},
    ("api/v1/director/salary-payouts", "POST"): {"access": {}, "expect": {"CEO": _CMD}, "body": {}},
    ("api/v1/director/salary-offsets", "POST"): {"access": {}, "expect": {"CEO": _CMD}, "body": {}},
    ("api/v1/director/company-expense-payments", "POST"): {"access": {}, "expect": {"CEO": _CMD}, "body": {}},
    ("api/v1/loans", "GET"): {"access": {"CEO": ALLOW}},
    ("api/v1/loans", "POST"): {"access": {}, "expect": {"CEO": _CMD}, "body": {}},
    ("api/v1/loans/<uuid:pk>", "GET"): _unknown("loans/{u}"),
    ("api/v1/loans/<uuid:pk>/schedule", "GET"): _unknown("loans/{u}/schedule"),
    ("api/v1/loans/<uuid:pk>/schedule", "PUT"): _unknown("loans/{u}/schedule", body={}),
    ("api/v1/loans/<uuid:pk>/interest-preview", "GET"): _unknown("loans/{u}/interest-preview"),
    ("api/v1/loans/<uuid:pk>/drawdowns", "POST"): _unknown("loans/{u}/drawdowns", body={}),
    ("api/v1/loans/<uuid:pk>/interest-accruals", "POST"): _unknown("loans/{u}/interest-accruals", body={}),
    ("api/v1/loans/<uuid:pk>/repayments", "POST"): _unknown("loans/{u}/repayments", body={}),
    # --- recurring: список видят все роли (не-CEO — только графики, где они ответственные); команды — CEO ---
    ("api/v1/recurring-schedules", "GET"): {"access": _ALL_ROLES_ALLOW},
    ("api/v1/recurring-schedules", "POST"): {"access": {}, "expect": {"CEO": _CMD}, "body": {}},
    ("api/v1/recurring-schedules/<uuid:pk>", "GET"): _unknown("recurring-schedules/{u}"),
    ("api/v1/recurring-schedules/<uuid:pk>", "PATCH"): _unknown("recurring-schedules/{u}", body={}),
    ("api/v1/recurring-schedules/<uuid:pk>/approve", "POST"): _unknown("recurring-schedules/{u}/approve", body={}),
    ("api/v1/recurring-schedules/<uuid:pk>/suspend", "POST"): _unknown("recurring-schedules/{u}/suspend", body={}),
    ("api/v1/recurring-schedules/<uuid:pk>/resume", "POST"): _unknown("recurring-schedules/{u}/resume", body={}),
    ("api/v1/recurring-schedules/<uuid:pk>/terminate", "POST"): _unknown("recurring-schedules/{u}/terminate", body={}),
    ("api/v1/recurring-schedules/<uuid:pk>/occurrences", "GET"): _unknown("recurring-schedules/{u}/occurrences"),
    ("api/v1/recurring-occurrences/<uuid:pk>/amount", "POST"): _unknown("recurring-occurrences/{u}/amount", body={}),
})

_STAFF_ALLOW = {"CEO": ALLOW, "ACCOUNTANT": ALLOW}
MATRIX.update({
    # --- решения №82–84 (docs/RBAC_MATRIX.md, строки №82–84) ---
    ("api/v1/customer-receipts/allocation-summary", "GET"): {
        # сводка задолженности заказчика — только CEO; без customer_id CEO получает 400
        "access": {}, "expect": {"CEO": (200, 400)}},
    ("api/v1/payroll-settings", "GET"): {"access": _STAFF_ALLOW},
    ("api/v1/payroll-settings", "PUT"): {"access": {}, "expect": {"CEO": _CMD}, "body": {}},
    ("api/v1/employees/<uuid:pk>/accountable-debt", "GET"): _unknown("employees/{u}/accountable-debt"),
    ("api/v1/payroll-sheets/<uuid:pk>/history", "GET"): _unknown("payroll-sheets/{u}/history"),
    ("api/v1/payroll-sheets/<uuid:pk>/refresh", "POST"): _unknown("payroll-sheets/{u}/refresh", body={}),
    ("api/v1/payroll-sheets/<uuid:pk>/withholdings", "GET"): _unknown("payroll-sheets/{u}/withholdings"),
    ("api/v1/payroll-sheets/<uuid:pk>/withholdings", "POST"): _unknown("payroll-sheets/{u}/withholdings", body={}),
    ("api/v1/payroll-withholdings/<uuid:pk>/approve", "POST"): _unknown("payroll-withholdings/{u}/approve", body={}),
    ("api/v1/payroll-withholdings/<uuid:pk>/reject", "POST"): _unknown("payroll-withholdings/{u}/reject", body={}),
})

# Административный бюджет (A3-05b): RBAC_MATRIX.md стр. 80 — «Бюджеты проектов и адм. бюджет» только CEO (У).
# Остальным ролям — 404 раньше разбора тела (для несуществующего объекта у CEO допустимы 400/404).
def _ADM_U(tail):
    return lambda w: f"admin-budget/versions/{_UNKNOWN}{tail}"


MATRIX.update({
    ("api/v1/admin-budget", "GET"): {"access": CEO_ONLY, "path": lambda w: "admin-budget?year=2027"},
    # реестр 1500 в RBAC_MATRIX.md отдельной строкой не назван: данные главной книги — строгий вариант, только CEO
    ("api/v1/fixed-assets", "GET"): {"access": CEO_ONLY},
    ("api/v1/admin-budget/versions", "GET"): {"access": CEO_ONLY},
    ("api/v1/admin-budget/versions", "POST"): {"access": {}, "expect": {"CEO": _CMD}, "body": {}},
    ("api/v1/admin-budget/versions/<uuid:pk>", "GET"): _unknown("admin-budget/versions/{u}"),
    ("api/v1/admin-budget/versions/<uuid:pk>", "PUT"): {
        "access": {}, "expect": {"CEO": (400, 404)}, "body": {}, "path": _ADM_U("")},
    ("api/v1/admin-budget/versions/<uuid:pk>/approve", "POST"): {
        "access": {}, "expect": {"CEO": (400, 404)}, "body": {}, "path": _ADM_U("/approve")},
})
