from apps.ledger.exceptions import LedgerError


class AdjustmentError(LedgerError):
    code_name = "adjustment_error"


class NotFound(AdjustmentError):
    """Чужое и скрытое неотличимы от несуществующего (канон: 404)."""

    code_name = "not_found"
    http_status = 404


class InvalidState(AdjustmentError):
    code_name = "invalid_state"
    http_status = 409


class NotAdjustable(AdjustmentError):
    code_name = "not_adjustable"
