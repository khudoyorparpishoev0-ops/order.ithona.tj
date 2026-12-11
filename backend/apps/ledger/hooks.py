"""Точки расширения главной книги: модули-владельцы денежных счетов обновляют свои остатки в транзакции проводки."""
_money_hooks = []


def register_money_hook(fn):
    """fn(company_id, lines: list[EntryLine], entry: JournalEntry, allow_negative_balance: bool) -> None"""
    if fn not in _money_hooks:
        _money_hooks.append(fn)


def run_money_hooks(company_id, lines, entry, allow_negative_balance):
    for fn in _money_hooks:
        fn(company_id, lines, entry, allow_negative_balance)
