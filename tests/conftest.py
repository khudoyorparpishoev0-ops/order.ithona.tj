"""Независимые тесты AGENT-05: используют общие фикстуры backend/conftest.py, но собственные проверки."""

import importlib.util
import pathlib
import sys

BACKEND = pathlib.Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

_spec = importlib.util.spec_from_file_location("backend_fixtures", BACKEND / "conftest.py")
backend_fixtures = importlib.util.module_from_spec(_spec)
sys.modules["backend_fixtures"] = backend_fixtures
_spec.loader.exec_module(backend_fixtures)

from backend_fixtures import *  # noqa: E402,F401,F403 — фикстуры company, users, api_client_for, …
from backend_fixtures import as_owner, make_company, make_user  # noqa: E402,F401


def use_default_company(company):
    """Строгий режим: тело теста без явного контекста работает в компании `company` — так же, как фикстура
    `company` задаёт контекст по умолчанию (backend/conftest.py). Нужна тестам, создающим компанию сами
    (hypothesis). Вне строгого режима ничего не делает."""
    from django.db import connection

    if backend_fixtures.STRICT_APP_ROLE:
        connection._fin_default = str(company.pk)
        # Контекст по умолчанию применяется только к пустому app.company_id; у hypothesis в нём может
        # остаться компания предыдущего примера — сбрасываем явно.
        with connection.cursor() as cur:
            cur.execute(backend_fixtures._SET_CTX, [str(company.pk), "", "CEO"])


def pytest_configure(config):
    """Маркеры регистрируются здесь, чтобы работал и раздельный запуск (tests/pytest.ini), и совместный из backend."""
    # Собственный pytest_configure перекрывает импортированный из backend/conftest.py: без явного вызова
    # в строгом режиме (TEST_AS_APP_ROLE=2) не включалось отслеживание rls_context и не регистрировался db_owner.
    backend_fixtures.pytest_configure(config)
    config.addinivalue_line("markers", "backup: учения по резервному копированию и восстановлению")
    config.addinivalue_line("markers", "concurrency: тесты с настоящими параллельными транзакциями")
