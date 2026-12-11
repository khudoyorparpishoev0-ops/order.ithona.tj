"""Декларативная матрица «маршрут × метод × роль → ожидаемый результат».

Источник прав — docs/RBAC_MATRIX.md. КАЖДЫЙ новый эндпоинт обязан получить строку здесь:
страж в test_rbac_matrix.py падает, если маршрут из URL-конфигурации отсутствует в матрице.

Значения:
  ALLOW   — роль с полноценной сессией получает успешный ответ (не 401/403/404);
  DENY    — 403 или 404 (закрытый ресурс для роли «не существует»);
  PUBLIC  — доступно без аутентификации (явный, минимальный список).
Ключ: (имя маршрута, МЕТОД). Значение: одно слово для всех ролей либо словарь по ролям
(не указанная в словаре роль = DENY). Необязательные поля строки:
  "body": тело запроса; "kwargs": функция(ctx) -> параметры пути; "ok": допустимые коды успеха.
"""

ALLOW, DENY, PUBLIC = "ALLOW", "DENY", "PUBLIC"
ROLES = ("CEO", "CASHIER", "ACCOUNTANT", "CHIEF_ENGINEER", "REQUESTER")
ALL = {r: ALLOW for r in ROLES}
CEO_ONLY = {"CEO": ALLOW}

MATRIX: dict[tuple[str, str], dict] = {
    # identity — вход и сессия
    ("auth-csrf", "GET"): {"access": PUBLIC},
    ("auth-login", "POST"): {"access": PUBLIC, "skip_call": "проверяется в test_auth_independent.py"},
    ("auth-logout", "POST"): {"access": ALL},
    ("auth-me", "GET"): {"access": ALL},
}


def access_for(entry: dict, role: str) -> str:
    acc = entry["access"]
    if isinstance(acc, str):
        return acc
    return acc.get(role, DENY)
