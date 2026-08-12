"""Application-level exceptions, mapped to HTTP responses in app.main."""


class AppError(Exception):
    """Base for exceptions that should be rendered as a JSON error response."""

    status_code = 500
    error_code = "internal_error"

    def __init__(self, message: str = "") -> None:
        self.message = message or self.error_code
        super().__init__(self.message)


class NotFoundError(AppError):
    status_code = 404
    error_code = "not_found"


class PermissionDeniedError(AppError):
    status_code = 403
    error_code = "permission_denied"


class ValidationError(AppError):
    status_code = 422
    error_code = "validation_error"


class ConflictError(AppError):
    status_code = 409
    error_code = "conflict"
