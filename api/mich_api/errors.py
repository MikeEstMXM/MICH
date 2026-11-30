"""One error shape for the whole API: {"error": {"code", "message", "field"?}}."""
from __future__ import annotations


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, field: str | None = None, headers: dict | None = None,
                 extra: dict | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.field = status, code, message, field
        self.headers, self.extra = headers or {}, extra or {}

    def body(self) -> dict:
        err = {"code": self.code, "message": self.message, **self.extra}
        if self.field:
            err["field"] = self.field
        return {"error": err}


def bad(code: str, message: str, field: str | None = None, **extra) -> ApiError:
    return ApiError(422, code, message, field, extra=extra)
