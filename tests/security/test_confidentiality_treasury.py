"""Независимая проверка конфиденциальности казначейства и главной книги (модули AGENT-02).

Требование директора (команда STAGE 1, п. 5): домашняя касса (1010) и «Деньги у генерального директора» (1005)
существуют только в контексте CEO. Остальные роли не получают о них ничего — ни через списки, карточки, итоги,
счётчики, тексты ошибок, ни через различие ответов «закрыто» / «не существует». Источники: ТЗ §8–§10,
RBAC_MATRIX.md (OL-5, OL-8, OL-12), канон §9.1. Данные вымышленные.
"""

import json
import uuid
from decimal import Decimal

import pytest
from backend_fixtures import client_for, make_user
from django.db import connection

from apps.core.rls import rls_context
from apps.treasury import services as tr

from .world import (
    HOME_AMOUNT,
    NOBODY,
    ONHAND_AMOUNT,
    as_user,
    build_treasury_world,
    build_world,
    call,
    strip_volatile,
    tkey,
)

D = Decimal
NON_CEO = ("CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER")
A = "/api/v1/"


@pytest.fixture
def w(company, users):
    """Мир с передачами плюс конфиденциальные сверка и обмен директора."""
    world = build_treasury_world(company, users)
    ceo = users["CEO"]
    with as_user(ceo):
        world["x_home"] = tr.exchange_currency(
            company_id=company.pk, actor_id=ceo.pk, from_account_id=world["home_usd"].pk,
            to_account_id=world["home"].pk, amount_from=D("100.00"), amount_to=D("1093.31"), idempotency_key=tkey())
        world["rec_onhand"] = tr.reconcile_cash(
            company_id=company.pk, actor_id=ceo.pk, money_account_id=world["home_usd"].pk, day=world["today"],
            actual=D("2900.00"), idempotency_key=tkey())
        world["reservation"] = tr.create_reservation(
            company_id=company.pk, actor_id=ceo.pk, payment_request_id=uuid.uuid4(), currency="TJS",
            amount=D("654321.09"), funding_mode="FUNDED")
    return world


def secrets_of(world) -> list[str]:
    """Строки, появление которых в ответе не-CEO означает утечку."""
    hidden = [world[k] for k in ("onhand", "home", "home_usd")]
    out = [str(a.pk) for a in hidden] + [a.name for a in hidden]
    out += ["HOME_CASH", "CEO_ON_HAND", "Секретн", str(world["t_instant"].pk), str(world["x_home"].pk),
            str(world["rec_onhand"].pk), str(world["reservation"].pk)]
    # приметные суммы: остатки 1005/1010, общий фонд, резерв по фонду, конфиденциальные операции
    out += [str(HOME_AMOUNT), str(ONHAND_AMOUNT), "776623.45", "777716.76", "50421.07", "50821.07", "654321.09",
            "1093.31", "2900.00", "3000.00"]
    return out


def reachable_gets(world, role) -> list[str]:
    paths = [A + p for p in ("money-accounts", "money-accounts?limit=200", "transfers", "transfers?limit=200",
                             "transfers?status=RECEIVED", "cash-reconciliations", "fx-exchanges", "treasury/summary",
                             "reservations", "auth/me")]
    for key in ("office", "office_usd", "bank", "adv", "onhand", "home", "home_usd"):
        paths += [f"{A}money-accounts/{world[key].pk}", f"{A}money-accounts/{world[key].pk}/operations",
                  f"{A}cash-reconciliations/preview?money_account_id={world[key].pk}&date={world['today']}",
                  f"{A}cash-reconciliations?money_account_id={world[key].pk}"]
    for key in ("t_created", "t_sent", "t_disc", "t_ceo", "t_instant"):
        paths.append(f"{A}transfers/{world[key].pk}")
    return paths


@pytest.mark.django_db
@pytest.mark.parametrize("role", NON_CEO)
def test_no_confidential_data_in_any_readable_response(role, w, api_client_for):
    client, leaks = api_client_for(role), []
    for path in reachable_gets(w, role):
        resp = client.get(path)
        text = resp.content.decode()
        for secret in secrets_of(w):
            if secret in text:
                leaks.append((path, resp.status_code, secret))
    assert not leaks, f"{role}: конфиденциальные данные в ответах: {leaks}"


@pytest.mark.django_db
def test_ceo_sees_everything_control(w, api_client_for):
    """Контроль: те же строки CEO видит — значит, проверка выше не пустая."""
    client = api_client_for("CEO")
    text = "".join(client.get(p).content.decode() for p in reachable_gets(w, "CEO"))
    missing = [s for s in secrets_of(w) if s not in text and s not in ("Секретн", "50821.07", "776623.45")]
    assert not missing, missing


def _pairs(world):
    """(метод, путь/тело со скрытым объектом, путь/тело с несуществующим id)."""
    home, onhand, home_usd, office = (str(world[k].pk) for k in ("home", "onhand", "home_usd", "office"))
    inst, today = str(world["t_instant"].pk), str(world["today"])

    def acc(i):
        return f"{A}money-accounts/{i}"

    return {
        "account": ("GET", acc(home), acc(NOBODY), None, None),
        "account-1005": ("GET", acc(onhand), acc(NOBODY), None, None),
        "operations": ("GET", acc(home) + "/operations", acc(NOBODY) + "/operations", None, None),
        "opening": ("POST", acc(home) + "/opening-balance", acc(NOBODY) + "/opening-balance",
                    {"amount": "1.00", "date": today}, {"amount": "1.00", "date": today}),
        "transfer": ("GET", f"{A}transfers/{inst}", f"{A}transfers/{NOBODY}", None, None),
        "transfer-send": ("POST", f"{A}transfers/{inst}/send", f"{A}transfers/{NOBODY}/send", {}, {}),
        "transfer-confirm": ("POST", f"{A}transfers/{inst}/confirm-receipt", f"{A}transfers/{NOBODY}/confirm-receipt",
                             {}, {}),
        "transfer-disc": ("POST", f"{A}transfers/{inst}/report-discrepancy",
                          f"{A}transfers/{NOBODY}/report-discrepancy", {"received_amount": "1.00"},
                          {"received_amount": "1.00"}),
        "transfer-cancel": ("POST", f"{A}transfers/{inst}/cancel", f"{A}transfers/{NOBODY}/cancel", {}, {}),
        "transfer-resolve": ("POST", f"{A}transfers/{inst}/resolve-discrepancy",
                             f"{A}transfers/{NOBODY}/resolve-discrepancy",
                             {"resolution": "LOSS", "adjustment_id": NOBODY, "reason": "x"},
                             {"resolution": "LOSS", "adjustment_id": NOBODY, "reason": "x"}),
        "create-from-hidden": ("POST", A + "transfers", A + "transfers",
                               {"from_money_account_id": home, "to_money_account_id": office, "amount": "1.00",
                                "purpose": "x"},
                               {"from_money_account_id": NOBODY, "to_money_account_id": office, "amount": "1.00",
                                "purpose": "x"}),
        "create-to-hidden": ("POST", A + "transfers", A + "transfers",
                             {"from_money_account_id": office, "to_money_account_id": onhand, "amount": "1.00",
                              "purpose": "x"},
                             {"from_money_account_id": office, "to_money_account_id": NOBODY, "amount": "1.00",
                              "purpose": "x"}),
        "instant": ("POST", A + "transfers/instant", A + "transfers/instant",
                    {"from_money_account_id": home, "to_money_account_id": onhand, "amount": "1.00"},
                    {"from_money_account_id": NOBODY, "to_money_account_id": str(uuid.UUID(int=0xBEEF)),
                     "amount": "1.00"}),
        "reconcile": ("POST", A + "cash-reconciliations", A + "cash-reconciliations",
                      {"money_account_id": home, "date": today, "actual_balance": "1.00"},
                      {"money_account_id": NOBODY, "date": today, "actual_balance": "1.00"}),
        "preview": ("GET", f"{A}cash-reconciliations/preview?money_account_id={home}&date={today}",
                    f"{A}cash-reconciliations/preview?money_account_id={NOBODY}&date={today}", None, None),
        "fx": ("POST", A + "fx-exchanges", A + "fx-exchanges",
               {"from_money_account_id": office, "to_money_account_id": home_usd, "from_amount": "11.00",
                "to_amount": "1.00"},
               {"from_money_account_id": office, "to_money_account_id": NOBODY, "from_amount": "11.00",
                "to_amount": "1.00"}),
        "fx-quote": ("POST", A + "fx-exchanges/quote", A + "fx-exchanges/quote",
                     {"from_money_account_id": home_usd, "to_money_account_id": office, "from_amount": "1.00",
                      "to_amount": "11.00"},
                     {"from_money_account_id": NOBODY, "to_money_account_id": office, "from_amount": "1.00",
                      "to_amount": "11.00"}),
    }


PAIR_NAMES = ["account", "account-1005", "operations", "opening", "transfer", "transfer-send", "transfer-confirm",
              "transfer-disc", "transfer-cancel", "transfer-resolve", "create-from-hidden", "create-to-hidden",
              "instant", "reconcile", "preview", "fx", "fx-quote"]
# CEO-only маршруты отвечают 403 вместо 404 (D-09) — ответы при этом одинаковы для скрытого и несуществующего.
STATUS_403_KNOWN = {"opening", "transfer-resolve"}


@pytest.mark.django_db
@pytest.mark.parametrize("name", PAIR_NAMES)
@pytest.mark.parametrize("role", NON_CEO)
def test_hidden_object_is_indistinguishable_from_nonexistent(role, name, w, api_client_for):
    """Ответ на конфиденциальный объект обязан совпадать с ответом на несуществующий id — по коду и по телу."""
    method, hidden_path, ghost_path, hidden_body, ghost_body = _pairs(w)[name]
    client = api_client_for(role)
    a = call(client, method, hidden_path, hidden_body)
    b = call(client, method, ghost_path, ghost_body)
    assert a.status_code == b.status_code, f"{role}/{name}: {a.status_code} против {b.status_code} — объект различим"
    assert strip_volatile(a.json()) == strip_volatile(b.json()), f"{role}/{name}: тела ответов различаются"
    assert a.status_code >= 400
    for secret in secrets_of(w):
        assert secret not in a.content.decode()
    if name not in STATUS_403_KNOWN:
        assert a.status_code == 404, f"{role}/{name}: ожидался 404, получен {a.status_code}"


@pytest.mark.django_db
def test_transfer_from_ceo_shows_cashier_only_general_director(w, users, api_client_for, company):
    """Канон §9.1: передача 1005 → 1020 — для кассира отправитель «Генеральный директор», без счёта."""
    client, t = api_client_for("CASHIER"), w["t_ceo"]
    body = client.get(f"{A}transfers/{t.pk}").json()
    assert body["from"] == {"display": "Генеральный директор"}
    assert body["to"]["id"] == str(w["office"].pk)
    listed = [r for r in client.get(A + "transfers").json()["results"] if r["id"] == str(t.pk)]
    assert listed and listed[0]["from"] == {"display": "Генеральный директор"}
    resp = call(client, "POST", f"{A}transfers/{t.pk}/confirm-receipt", {})
    assert resp.status_code == 200 and resp.json()["status"] == "RECEIVED"
    assert resp.json()["from"] == {"display": "Генеральный директор"}
    ops = client.get(f"{A}money-accounts/{w['office'].pk}/operations").content.decode()
    for secret in secrets_of(w):
        assert secret not in ops and secret not in json.dumps(resp.json(), ensure_ascii=False)
    # на уровне БД: проводка отправки (затрагивает 1005) кассиру не видна целиком, проводка получения — видна
    with rls_context(company.pk, user_id=users["CASHIER"].pk, role="CASHIER"), connection.cursor() as cur:
        cur.execute("SELECT count(*) FROM ledger_journal_entry WHERE id = %s", [t.send_entry_id])
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT count(*) FROM ledger_entry_line WHERE entry_id = %s", [t.send_entry_id])
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT count(*) FROM ledger_journal_entry WHERE source_id = %s", [t.pk])
        assert cur.fetchone()[0] == 1


@pytest.mark.django_db
def test_transfer_to_ceo_never_reveals_destination_account(w, users, api_client_for, company):
    """Кассир передаёт деньги директору, не зная его счетов; счёт зачисления остаётся скрытым и после получения."""
    cashier_client, ceo, cid = api_client_for("CASHIER"), users["CEO"], company.pk
    resp = call(cashier_client, "POST", A + "transfers",
                {"from_money_account_id": str(w["office"].pk), "to_ceo": True, "amount": "150.00",
                 "purpose": "QA: сдача выручки"})
    assert resp.status_code == 201, resp.content
    tid = resp.json()["id"]
    assert resp.json()["to"] == {"display": "Генеральный директор"}
    assert call(cashier_client, "POST", f"{A}transfers/{tid}/send", {}).status_code == 200
    with as_user(ceo):
        tr.confirm_transfer(company_id=cid, actor_id=ceo.pk, transfer_id=uuid.UUID(tid),
                            received_amount=D("150.00"), idempotency_key=tkey(), to_account_id=w["home"].pk)
    after = cashier_client.get(f"{A}transfers/{tid}")
    assert after.json()["status"] == "RECEIVED" and after.json()["to"] == {"display": "Генеральный директор"}
    for secret in secrets_of(w):
        assert secret not in after.content.decode()


@pytest.mark.django_db
@pytest.mark.xfail(strict=True, reason="AUDIT_FINDINGS D-17: строка передачи в БД хранит id конфиденциального счёта")
def test_transfer_row_does_not_expose_confidential_account_id_at_db_level(w, users, company):
    """Второй контур: участнику передачи (кассиру) строка treasury_transfer видна, а в ней — id счёта 1005/1010.
    API эти поля не отдаёт, но прямым SQL под ролью приложения идентификатор скрытого счёта читается."""
    hidden = {str(w[k].pk) for k in ("onhand", "home", "home_usd")}
    with rls_context(company.pk, user_id=users["CASHIER"].pk, role="CASHIER"), connection.cursor() as cur:
        cur.execute("SELECT from_account_id, to_account_id FROM treasury_transfer")
        seen = {str(v) for row in cur.fetchall() for v in row if v is not None}
    assert not seen & hidden, "кассир читает из БД идентификаторы конфиденциальных счетов"


@pytest.mark.django_db
@pytest.mark.parametrize("role", NON_CEO)
def test_database_hides_confidential_rows_from_role(role, w, users, company):
    """Второй контур (RLS): даже прямым SQL под ролью приложения конфиденциальные строки не читаются."""
    hidden = [w[k].pk for k in ("onhand", "home", "home_usd")]
    with rls_context(company.pk, user_id=users[role].pk, role=role), connection.cursor() as cur:
        checks = {
            "счета": ("SELECT count(*) FROM treasury_money_account WHERE id = ANY(%s)", [hidden]),
            "остатки": ("SELECT count(*) FROM treasury_money_account_balance WHERE money_account_id = ANY(%s)",
                        [hidden]),
            "строки 1005/1010": ("SELECT count(*) FROM ledger_entry_line WHERE account_code IN ('1005','1010')", []),
            "строки по счетам": ("SELECT count(*) FROM ledger_entry_line WHERE money_account_id = ANY(%s)", [hidden]),
            "счета плана": ("SELECT count(*) FROM ledger_account WHERE code IN ('1005','1010','2050','2060','3010')",
                            []),
            "мгновенная передача": ("SELECT count(*) FROM treasury_transfer WHERE id = %s", [w["t_instant"].pk]),
            "сверка": ("SELECT count(*) FROM treasury_cash_reconciliation WHERE id = %s", [w["rec_onhand"].pk]),
            "обмен": ("SELECT count(*) FROM treasury_fx_exchange WHERE id = %s", [w["x_home"].pk]),
            "конфиденциальные проводки": ("SELECT count(*) FROM ledger_journal_entry WHERE is_confidential", []),
        }
        seen = {}
        for name, (sql, params) in checks.items():
            cur.execute(sql, params)
            seen[name] = cur.fetchone()[0]
    assert not any(seen.values()), f"{role} читает прямым SQL: {seen}"


@pytest.mark.django_db
@pytest.mark.xfail(strict=True, reason="AUDIT_FINDINGS D-10: сквозные номера проводок и передач выдают число скрытых")
def test_visible_sequence_numbers_do_not_count_hidden_operations(company, users, api_client_for):
    """Счётчики и метаданные: по номерам своих операций кассир не должен вычислять, сколько операций было
    у директора между ними (5 мгновенных передач 1005↔1010 — 5 «пропавших» номеров)."""
    w = build_treasury_world(company, users, with_transfers=False)
    ceo, cashier, cid = users["CEO"], users["CASHIER"], company.pk

    def cashier_transfer():
        with as_user(cashier):
            t = tr.create_transfer(company_id=cid, actor_id=cashier.pk, from_account_id=w["office"].pk,
                                   to_account_id=w["bank"].pk, amount=D("10.00"), purpose="QA", idempotency_key=tkey())
            return tr.send_transfer(company_id=cid, actor_id=cashier.pk, transfer_id=t.pk, idempotency_key=tkey())

    cashier_transfer()
    with as_user(ceo):
        for _ in range(5):
            tr.instant_transfer(company_id=cid, actor_id=ceo.pk, from_account_id=w["home"].pk,
                                to_account_id=w["onhand"].pk, amount=D("1.00"), purpose="", idempotency_key=tkey())
    cashier_transfer()
    client = api_client_for("CASHIER")
    numbers = sorted(r["number"] for r in client.get(A + "transfers").json()["results"])
    ops = sorted(r["number"] for r in client.get(f"{A}money-accounts/{w['office'].pk}/operations").json()["results"]
                 if r["operation_type"] == "TRANSFER_SEND")
    assert numbers[1] - numbers[0] == 1, f"номера передач кассира {numbers}: видно 5 скрытых передач"
    assert ops[1] - ops[0] == 1, f"номера проводок кассира {ops}: видно скрытые проводки"


@pytest.mark.django_db
def test_own_balance_only_and_accountant_sees_no_bank_or_cash_balance(w, api_client_for):
    """OL-8: суммарные показатели — только по доступным строкам; бухгалтер не видит остатков кассы и банка."""
    cashier = api_client_for("CASHIER").get(A + "money-accounts").json()["results"]
    assert {r["id"] for r in cashier} == {str(w["office"].pk), str(w["office_usd"].pk)}
    assert all("is_confidential" not in r for r in cashier)
    accountant = api_client_for("ACCOUNTANT")
    rows = accountant.get(A + "money-accounts").json()["results"]
    assert {r["id"] for r in rows} == {str(w["bank"].pk), str(w["adv"].pk)}
    bank = next(r for r in rows if r["id"] == str(w["bank"].pk))
    assert "balance" not in bank, "бухгалтер не должен видеть общий банковский остаток (ТЗ §10.3)"
    assert accountant.get(f"{A}money-accounts/{w['bank'].pk}/operations").status_code == 404
    text = accountant.get(A + "transfers").content.decode() + accountant.get(A + "money-accounts").content.decode()
    for balance in ("9500.00", "20250.00", "10000.00", "20000.00"):  # остатки офисной кассы и банка
        assert balance not in text
    for role in ("CHIEF_ENGINEER", "REQUESTER"):
        client = api_client_for(role)
        for path in ("money-accounts", "transfers", "cash-reconciliations", "fx-exchanges"):
            resp = client.get(A + path)
            assert resp.status_code == 404 or resp.json()["results"] == [], (role, path)


@pytest.mark.django_db
def test_error_messages_do_not_reveal_balances(w, api_client_for):
    client = api_client_for("CASHIER")
    resp = call(client, "POST", A + "transfers",
                {"from_money_account_id": str(w["office"].pk), "to_money_account_id": str(w["bank"].pk),
                 "amount": "999999.00", "purpose": "QA: больше остатка"})
    assert resp.status_code == 201
    sent = call(client, "POST", f"{A}transfers/{resp.json()['id']}/send", {})
    assert sent.status_code == 409 and sent.json()["error"]["code"] == "insufficient_funds"
    assert not any(ch.isdigit() for ch in json.dumps(sent.json()["error"], ensure_ascii=False))
    fx = call(client, "POST", A + "fx-exchanges",
              {"from_money_account_id": str(w["office_usd"].pk), "to_money_account_id": str(w["office"].pk),
               "from_amount": "5000.00", "to_amount": "50000.00"})
    assert fx.status_code == 409
    assert not any(ch.isdigit() for ch in json.dumps(fx.json()["error"], ensure_ascii=False))


@pytest.mark.django_db
def test_other_company_gets_nothing(w, other_company, api_client_for):
    """Изоляция компаний: директор чужой компании не видит и не может тронуть ни один объект казначейства."""
    client = client_for(make_user(other_company, "CEO"))
    for path in ("money-accounts", "transfers", "cash-reconciliations", "fx-exchanges", "reservations"):
        assert client.get(A + path).json()["results"] == [], path
    assert client.get(A + "treasury/summary").json()["results"] == []
    ghost = client.get(f"{A}money-accounts/{NOBODY}")
    for key in ("office", "home", "onhand", "bank"):
        for suffix in ("", "/operations"):
            resp = client.get(f"{A}money-accounts/{w[key].pk}{suffix}")
            assert resp.status_code == 404 and strip_volatile(resp.json()) == strip_volatile(ghost.json())
    for key in ("t_created", "t_sent", "t_ceo", "t_instant"):
        assert client.get(f"{A}transfers/{w[key].pk}").status_code == 404
        for action in ("send", "confirm-receipt", "cancel"):
            assert call(client, "POST", f"{A}transfers/{w[key].pk}/{action}", {}).status_code == 404
    resp = call(client, "POST", A + "transfers",
                {"from_money_account_id": str(w["office"].pk), "to_money_account_id": str(w["bank"].pk),
                 "amount": "1.00", "purpose": "чужое"})
    assert resp.status_code == 404
    resp = call(client, "POST", f"{A}money-accounts/{w['office'].pk}/opening-balance",
                {"amount": "1.00", "date": str(w["today"])})
    assert resp.status_code == 404
    from apps.treasury.models import Transfer

    assert Transfer.unscoped.get(pk=w["t_created"].pk).status == "CREATED"


# ---------------------------------------------------------------- замечания AGENT-02 о фундаменте

def _floats(node, path=""):
    if isinstance(node, float):
        yield path
    elif isinstance(node, dict):
        for k, v in node.items():
            yield from _floats(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _floats(v, f"{path}[{i}]")


@pytest.mark.django_db
def test_api_never_returns_money_as_float(company, users, api_client_for):
    """Канон §1.1: float запрещён. Суммы и курсы в JSON — строками (проверены все GET казначейства, проектов,
    договоров, бюджетов, справочников и identity под CEO)."""
    w = build_treasury_world(company, users)
    d = build_world(company, users["CEO"])
    ceo = users["CEO"]
    with as_user(ceo):
        tr.exchange_currency(company_id=company.pk, actor_id=ceo.pk, from_account_id=w["home_usd"].pk,
                             to_account_id=w["home"].pk, amount_from=D("100.00"), amount_to=D("1093.31"),
                             idempotency_key=tkey())
        tr.create_reservation(company_id=company.pk, actor_id=ceo.pk, payment_request_id=uuid.uuid4(),
                              currency="TJS", amount=D("10.10"), funding_mode="FUNDED")
    client = api_client_for("CEO")
    paths = ["money-accounts", "transfers", "treasury/summary", "reservations", "fx-exchanges", "cash-reconciliations",
             f"money-accounts/{w['office'].pk}", f"money-accounts/{w['office'].pk}/operations",
             f"cash-reconciliations/preview?money_account_id={w['office'].pk}&date={w['today']}",
             f"transfers/{w['t_disc'].pk}", "projects", f"projects/{d['project'].pk}",
             f"projects/{d['project'].pk}/contracts", f"projects/{d['project'].pk}/budgets",
             f"projects/{d['project'].pk}/budget-status", f"projects/{d['project'].pk}/budget-overruns",
             f"contracts/{d['contract'].pk}", f"budgets/{d['budget'].pk}", "suppliers", "customers",
             "expense-categories", "users", "auth/me"]
    found = {}
    for p in paths:
        resp = client.get(A + p)
        assert resp.status_code == 200, (p, resp.status_code)
        bad = list(_floats(resp.json()))
        if bad:
            found[p] = bad[:5]
    assert not found, f"числа с плавающей точкой в ответах API: {found}"


@pytest.mark.django_db
def test_app_role_cannot_delete_or_truncate_append_only_tables():
    """Замечание AGENT-02 «у fin_app есть DELETE на все таблицы»: для журнальных таблиц привилегии нет."""
    tables = ["ledger_entry_line", "audit_event", "core_fx_rate", "treasury_reservation_event",
              "treasury_cash_reconciliation", "treasury_fx_exchange", "projects_budget_overrun_approval",
              "identity_login_attempt"]
    with connection.cursor() as cur:
        for t in tables:
            cur.execute("SELECT has_table_privilege('fin_app', %s, 'DELETE'), has_table_privilege('fin_app', %s, "
                        "'TRUNCATE')", [t, t])
            assert cur.fetchone() == (False, False), t
        cur.execute("SELECT count(*) FROM information_schema.role_table_grants WHERE grantee = 'fin_app' "
                    "AND privilege_type = 'TRUNCATE'")
        assert cur.fetchone()[0] == 0


@pytest.mark.django_db
@pytest.mark.xfail(strict=True, reason="AUDIT_FINDINGS D-16: у fin_app остаётся DELETE на финансовые таблицы")
def test_app_role_has_no_delete_on_financial_tables():
    """Защита в глубину: штатного удаления этих строк в приложении нет, значит и привилегия не нужна. Сейчас
    проводку держит триггер, а передачу, резерв, закрытый период и источник остатков — только код приложения."""
    tables = ["ledger_journal_entry", "ledger_account", "ledger_fiscal_period", "ledger_opening_source",
              "treasury_transfer", "treasury_reservation", "treasury_money_account", "treasury_money_account_balance"]
    with connection.cursor() as cur:
        granted = []
        for t in tables:
            cur.execute("SELECT has_table_privilege('fin_app', %s, 'DELETE')", [t])
            if cur.fetchone()[0]:
                granted.append(t)
    assert not granted, f"fin_app может удалять строки: {granted}"
