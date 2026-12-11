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
