from apps.ledger.exceptions import LedgerError


class TreasuryError(LedgerError):
    code_name = "treasury_error"


class NotFound(TreasuryError):
    """Чужое и скрытое неотличимы от несуществующего (канон: 404)."""

    code_name = "not_found"
    http_status = 404


class Forbidden(TreasuryError):
    code_name = "forbidden"
    http_status = 403


class InvalidState(TreasuryError):
    code_name = "invalid_state"
    http_status = 409


class DirectionNotAllowed(TreasuryError):
    code_name = "transfer_direction_not_allowed"


class InstantNotAllowed(TreasuryError):
    code_name = "instant_transfer_not_allowed"


class InsufficientFreeFunds(TreasuryError):
    code_name = "insufficient_free_funds"
    http_status = 409


class FxRateRequired(TreasuryError):
    code_name = "fx_rate_required"


class AlreadyReconciled(TreasuryError):
    code_name = "already_reconciled"
    http_status = 409


class FxLimitExceeded(TreasuryError):
    code_name = "fx_limit_exceeded"


class NbtNotConfigured(TreasuryError):
    code_name = "fx_source_not_configured"
    http_status = 503


class FxRevaluationBackdated(TreasuryError):
    """Ручная переоценка задним числом при более поздних движениях валюты запрещена (строгий вариант)."""

    code_name = "fx_revaluation_backdated"
    http_status = 409
