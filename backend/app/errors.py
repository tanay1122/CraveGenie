"""Domain/application error type and REST mapping."""
from __future__ import annotations

from typing import Any

ERROR_STATUS: dict[str, int] = {
    "VALIDATION_ERROR": 422,
    "EMAIL_TAKEN": 409,
    "RESTAURANT_NOT_FOUND": 404,
    "DISH_NOT_FOUND": 404,
    "ORDER_NOT_FOUND": 404,
    "CART_EMPTY": 400,
    "RESTAURANT_CLOSED": 409,
    "DIET_VIOLATION": 422,
    "ALLERGEN_CONFLICT": 422,
    "ALLERGEN_UNKNOWN": 422,
    "ALLERGEN_UNVERIFIABLE": 422,
    "BUDGET_EXCEEDED": 422,
    "CART_RESTAURANT_CONFLICT": 409,
    "QUANTITY_LIMIT_EXCEEDED": 422,
    "CONFIRMATION_INVALID": 400,
    "CONFIRMATION_STALE": 409,
    "HIGH_VALUE_CONFIRMATION_REQUIRED": 409,
    "ORDER_NOT_CANCELLABLE": 409,
    "LOCATION_UNAVAILABLE": 422,
    "NO_ORDER_HISTORY": 404,
    "INTERNAL_ERROR": 500,
}


class AppError(Exception):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None, status_code: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details
        self.status_code = status_code or ERROR_STATUS.get(code, 400)

    def to_envelope(self) -> dict:
        err: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            err["details"] = self.details
        return {"ok": False, "error": err}

    def to_rest(self) -> dict:
        return {"error": {"code": self.code, "message": self.message, **({"details": self.details} if self.details else {})}}
