# Независимая проверка A5-03 «Security-тесты: обход прав через API, экспорт, файлы; изоляция компаний»

Проверяющий: AGENT-03 (в разработке A5-03 не участвовал). Дата: 13.12.2026. Ветка `agent/03-business-finance` после слияния `d100649`.

## Что проверено

1. **Покрытие маршрутов.** `tests/security/test_rbac_matrix.py::test_every_route_method_is_in_matrix` перечисляет все маршруты URL-конфигурации и падает, если пара «маршрут, метод» отсутствует в `rbac_matrix.py`; `test_matrix_has_no_stale_rows` ловит лишние строки. Все маршруты модулей AGENT-03 (`projects`, `requests`, `accountable`, `receivables`, `payables`, `loans`, `payroll`, `recurring`, `expenses`, `counterparties`, `catalog`) в матрице есть. Новые маршруты `director/*` (A3-09) добавлены в матрицу в этом же коммите.
2. **Экспорт и файлы.** Покрыты `test_report_access_by_code.py`, `test_confidentiality_all_channels.py`, `test_confidentiality_oracles.py`, `test_unattached_upload_delete.py`, `test_antivirus_independent.py`.
3. **Пустые проверки.** В `test_role_access` для «запрещённых» ролей проверяется код 404/403 либо пустой список (без утечки строк); отклонения от матрицы становятся явным xfail во время прогона, а не молчаливым прохождением. Пустых assert не найдено.
4. **Мутационная проверка** (в копии рабочего дерева, не закоммичено, возвращено `git checkout`; базовый прогон 55 passed):

| Мутация | Результат |
|---|---|
| M1: `ProjectFinanceView` открыт всем ролям | 5 passed — **выжила**: сервис `project_finance` сам вызывает `_require_ceo()` и возвращает 404 (двойная защита), это не слабость тестов |
| M1b: M1 + убрана проверка в сервисе | **4 failed** (`test_rbac_matrix`, `test_confidentiality_oracles`) — поймана |
| M2: `LoansView` открыт всем ролям | **8 failed** — поймана |
| M3: `AllocationSummaryView` (решение №82) открыт всем ролям | **4 failed** — поймана |

## Вердикт

**A5-03 принята независимо** (AGENT-03). Тесты ловят ослабление прав на уровне API и сервиса; покрытие маршрутов обеспечено автоматически. Ограничение: мутации делались только в модулях AGENT-03; изоляция компаний проверялась чтением тестов (`test_rls_guard.py`, `world.py`), без мутаций RLS.
