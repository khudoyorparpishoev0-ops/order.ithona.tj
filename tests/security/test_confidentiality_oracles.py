"""AGENT-05 (ночь 12–13.12.2026): каналы утечки данных директора, не покрытые обходом GET без параметров.

1. Прямые ссылки: каждый маршрут с одним параметром-идентификатором, подставленным идентификатором
   конфиденциального объекта (1005/1010, конфиденциальные передача, обмен, сверка, резерв, проводки),
   отвечает не-CEO ровно так же, как на случайный несуществующий идентификатор — тот же код и то же тело
   (нет «оракула существования» в кодах ответа и сообщениях об ошибках). Для GET и POST.
2. Фильтры: списки с фильтром по конфиденциальному счёту / коду счёта / имени не раскрывают ни строк,
   ни счётчиков (тело совпадает с фильтром по случайному идентификатору).
3. Фоновые задачи: после запуска задач графиков платежей и загрузки курсов (источник — заглушка)
   ни один GET-маршрут не-CEO не содержит секретов директора, задачи не создают уведомлений не-CEO с ними.
"""

import uuid

import pytest

from .test_confidentiality_treasury import NON_CEO, secrets_of, w  # noqa: F401
from .urlwalk import api_routes

pytestmark = pytest.mark.django_db
SKIP = ("logout", "download")


@pytest.fixture(autouse=True)
def _no_throttle(monkeypatch):
    """Обход сотен маршрутов упирается в ограничение частоты (429), и ответы перестают быть сравнимыми.
    Ограничение частоты проверяется отдельными тестами AGENT-01; здесь проверяется только содержимое."""
    from rest_framework.throttling import SimpleRateThrottle

    monkeypatch.setattr(SimpleRateThrottle, "allow_request", lambda self, request, view: True)


def _secret_ids(world):
    from apps.ledger.models import JournalEntry

    ids = [str(world[k].pk) for k in ("onhand", "home", "home_usd", "t_instant", "x_home", "rec_onhand",
                                      "reservation")]
    ids += [str(pk) for pk in JournalEntry.unscoped.filter(is_confidential=True).values_list("pk", flat=True)[:3]]
    return ids


def _one_param_routes(method):
    out = []
    for r in api_routes():
        if method not in r.methods or r.pattern.count("<") != 1 or any(s in r.pattern for s in SKIP):
            continue
        out.append(r.pattern)
    return sorted(set(out))


def _sub(pattern, value):
    i, j = pattern.index("<"), pattern.index(">")
    return "/" + pattern[:i] + value + pattern[j + 1:]


def _call(client, method, path):
    if method == "get":
        return client.get(path)
    return client.post(path, {}, format="json")


def _norm(resp, value, fake):
    """Код и тело ответа; у двоичных ответов (шаблоны XLSX с меткой времени) сравнивается только код —
    их содержимое на секреты проверяет поиск строк ниже и тесты экспорта."""
    if "json" not in resp.get("Content-Type", "") and "text" not in resp.get("Content-Type", ""):
        return resp.status_code, ""
    return resp.status_code, resp.content.decode(errors="replace").replace(value, fake)


@pytest.mark.parametrize("method", ["get", "post"])
@pytest.mark.parametrize("role", NON_CEO)
def test_direct_links_to_director_objects_are_indistinguishable_from_missing(role, method, w, api_client_for):  # noqa: F811
    client, diffs, fake = api_client_for(role), [], str(uuid.uuid4())
    routes = _one_param_routes(method)
    assert len(routes) > 20, routes
    secrets = secrets_of(w)
    for pattern in routes:
        miss = _norm(_call(client, method, _sub(pattern, fake)), fake, fake)
        for sid in _secret_ids(w):
            resp = _call(client, method, _sub(pattern, sid))
            got = _norm(resp, sid, fake)
            if got != miss:
                diffs.append((pattern, sid[:8], miss[0], got[0], got[1][:120]))
            text = resp.content.decode(errors="replace")
            leaked = [s for s in secrets if s in text and s != sid]
            if leaked:
                diffs.append((pattern, "LEAK", leaked))
    assert not diffs, f"{role} {method}: ответ на ссылку к объекту директора отличается от «не найдено»: {diffs[:15]}"


FILTERS = ("money_account_id", "account_id", "money_account", "source_money_account_id", "target_money_account_id")


@pytest.mark.parametrize("role", NON_CEO)
def test_list_filters_do_not_reveal_director_accounts(role, w, api_client_for):  # noqa: F811
    client, diffs, fake = api_client_for(role), [], str(uuid.uuid4())
    secrets = secrets_of(w)
    lists = [r.pattern for r in api_routes()
             if "get" in r.methods and "<" not in r.pattern and not any(s in r.pattern for s in SKIP + ("export",))]
    for pattern in lists:
        base = "/" + pattern
        for f in FILTERS:
            miss = _norm(client.get(f"{base}?{f}={fake}"), fake, fake)
            for key in ("onhand", "home", "home_usd"):
                sid = str(w[key].pk)
                resp = client.get(f"{base}?{f}={sid}")
                if _norm(resp, sid, fake) != miss:
                    diffs.append((base, f, key, miss[0], resp.status_code))
        for q in ("account_code=1005", "account_code=1010", "account=1005", "kind=CEO_ON_HAND", "kind=HOME_CASH",
                  "q=Секрет", "search=Секрет", "is_confidential=true"):
            text = client.get(f"{base}?{q}").content.decode(errors="replace")
            leaked = [s for s in secrets if s in text]
            if leaked:
                diffs.append((base, q, leaked[:3]))
    assert not diffs, f"{role}: фильтры раскрывают счета директора: {diffs[:15]}"


def test_background_tasks_leave_no_director_data_for_staff(w, api_client_for, monkeypatch):  # noqa: F811
    from apps.notifications.models import Notification
    from apps.recurring import tasks as rtasks
    from apps.treasury import fx
    from apps.treasury import tasks as ttasks

    class _Stub:
        def fetch(self, code, on_date):
            return "10.95000000"

    monkeypatch.setattr(fx, "_nbt_loader", _Stub())
    company_id = str(w["home"].company_id)
    manager = Notification.unscoped if hasattr(Notification, "unscoped") else Notification.objects
    for _ in range(2):  # повторный запуск фоновых задач (сценарий 35)
        rtasks.generate_due_requests(company_ids=[company_id])
        ttasks.load_nbt_rates(company_ids=[company_id])
    secrets = secrets_of(w)
    new = manager.exclude(recipient__role="CEO")
    bad = [n.pk for n in new for s in secrets
           if s in f"{n.params} {n.object_id}" or (n.is_confidential and True)]
    assert not bad, bad
    leaks = []
    for role in NON_CEO:
        client = api_client_for(role)
        for r in api_routes():
            if "get" in r.methods and "<" not in r.pattern and not any(s in r.pattern for s in SKIP + ("export",)):
                text = client.get("/" + r.pattern).content.decode(errors="replace")
                leaks += [(role, r.pattern, s) for s in secrets if s in text]
    assert not leaks, leaks[:20]
