"""Точки расширения главной книги: модуль-владелец денежных счетов (treasury) блокирует их и обновляет остатки
в транзакции проводки. Порядок (канон §1.5): блокировка money_account — до нумератора и аудита."""
_lock_hooks = []
_money_hooks = []


def register_lock_hook(fn):
    """fn(company_id, money_account_ids: set) -> None — блокирует счета по возрастанию id."""
    if fn not in _lock_hooks:
        _lock_hooks.append(fn)


def register_money_hook(fn):
    """fn(company_id, lines: list[EntryLine], entry: JournalEntry, allow_negative_balance: bool) -> None"""
    if fn not in _money_hooks:
        _money_hooks.append(fn)


def run_lock_hooks(company_id, money_account_ids):
    for fn in _lock_hooks:
        fn(company_id, money_account_ids)


def run_money_hooks(company_id, lines, entry, allow_negative_balance):
    for fn in _money_hooks:
        fn(company_id, lines, entry, allow_negative_balance)


# ---- корректировки: проводка со ссылкой на корректировку допустима только по утверждённой (канон §1.3)
_adjustment_validators = []


def register_adjustment_validator(fn):
    """fn(company_id, adjustment_id, target_type=None, target_id=None) -> None; бросает ошибку, если корректировка
    не существует, не утверждена или относится к другому объекту."""
    if fn not in _adjustment_validators:
        _adjustment_validators.append(fn)


def validate_adjustment(company_id, adjustment_id, target_type=None, target_id=None):
    from .exceptions import AdjustmentNotApproved

    if not _adjustment_validators:  # отказ по умолчанию: без модуля корректировок ссылка недействительна
        raise AdjustmentNotApproved("Корректировка не утверждена")
    for fn in _adjustment_validators:
        fn(company_id, adjustment_id, target_type=target_type, target_id=target_id)


# ---- запрет сторно по корректировке для проводок, у которых есть собственный порядок исправления
_reversal_guards = []


def register_reversal_guard(fn):
    """fn(entry: JournalEntry) -> str | None — причина, по которой проводку нельзя сторнировать корректировкой."""
    if fn not in _reversal_guards:
        _reversal_guards.append(fn)


def reversal_block_reason(entry):
    for fn in _reversal_guards:
        reason = fn(entry)
        if reason:
            return reason
    return None


# ---- проверки перед закрытием периода (docs/WORKFLOWS.md §9.1); модули-владельцы регистрируют свои
_close_checks = []


def register_close_check(fn):
    """fn(company_id, period_type, start_date, end_date) -> list[apps.ledger.periods.CloseIssue]"""
    if fn not in _close_checks:
        _close_checks.append(fn)


def run_close_checks(company_id, period_type, start_date, end_date) -> list:
    issues = []
    for fn in _close_checks:
        issues.extend(fn(company_id, period_type, start_date, end_date) or [])
    return issues


# ---- действия при закрытии периода (переоценка валютных статей и т. п.): выполняются в транзакции закрытия
# после прохождения чек-листа и до блокировки периода
_close_actions = []


def register_close_action(fn):
    """fn(company_id, actor_id, period_type, start_date, end_date) -> None"""
    if fn not in _close_actions:
        _close_actions.append(fn)


def run_close_actions(company_id, actor_id, period_type, start_date, end_date) -> None:
    for fn in _close_actions:
        fn(company_id, actor_id, period_type, start_date, end_date)
