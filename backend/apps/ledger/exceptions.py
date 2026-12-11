"""Ошибки главной книги. Все — DomainError с машинным кодом."""
from apps.core.api_errors import DomainError


class LedgerError(DomainError):
    code_name = "ledger_error"
    http_status = 422

    def __init__(self, message: str = "", details=None):
        super().__init__(self.code_name, message or self.code_name, status=self.http_status, details=details)


class UnbalancedEntry(LedgerError):
    code_name = "unbalanced_entry"


class MissingAnalytics(LedgerError):
    code_name = "missing_analytics"


class UnknownAccount(LedgerError):
    code_name = "unknown_account"


class UnknownOperationType(LedgerError):
    code_name = "unknown_operation_type"


class InvalidLine(LedgerError):
    code_name = "invalid_line"


class PeriodClosed(LedgerError):
    code_name = "period_closed"
    http_status = 409


class InsufficientFunds(LedgerError):
    code_name = "insufficient_funds"
    http_status = 409


class IdempotencyConflict(LedgerError):
    code_name = "idempotency_conflict"
    http_status = 409


class AlreadyReversed(LedgerError):
    code_name = "already_reversed"
    http_status = 409


class ReversalNotAllowed(LedgerError):
    code_name = "reversal_not_allowed"


class OpeningSourceConflict(LedgerError):
    code_name = "opening_source_conflict"


class AdjustmentNotApproved(LedgerError):
    code_name = "adjustment_not_approved"


class PeriodCloseBlocked(LedgerError):
    code_name = "period_close_blocked"


class NotFound(LedgerError):
    """Закрытое и несуществующее неотличимы (канон: 404)."""

    code_name = "not_found"
    http_status = 404


class BackupNotVerified(LedgerError):
    code_name = "backup_not_verified"
