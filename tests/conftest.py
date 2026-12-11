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
from backend_fixtures import make_company, make_user  # noqa: E402,F401


def pytest_configure(config):
    """Маркеры регистрируются здесь, чтобы работал и раздельный запуск (tests/pytest.ini), и совместный из backend."""
    config.addinivalue_line("markers", "backup: учения по резервному копированию и восстановлению")
    config.addinivalue_line("markers", "concurrency: тесты с настоящими параллельными транзакциями")
