"""Прикладні винятки та їх перетворення на локалізовані HTTP-відповіді."""
from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

from app.core.i18n import resolve_locale, translate


class AppError(Exception):
    """Базовий виняток бізнес-рівня з кодом повідомлення для локалізації."""

    status_code = status.HTTP_400_BAD_REQUEST

    def __init__(self, code: str, **params: object) -> None:
        super().__init__(code)
        self.code = code
        self.params = params


class NotFoundError(AppError):
    """Сутність не знайдено."""

    status_code = status.HTTP_404_NOT_FOUND

    def __init__(self, entity: str, entity_id: object) -> None:
        super().__init__("not_found", entity=entity, id=entity_id)


class ConflictError(AppError):
    """Порушення унікальності або цілісності даних."""

    status_code = status.HTTP_409_CONFLICT


class AuthError(AppError):
    """Помилка автентифікації."""

    status_code = status.HTTP_401_UNAUTHORIZED


class PermissionDeniedError(AppError):
    """Недостатньо прав."""

    status_code = status.HTTP_403_FORBIDDEN

    def __init__(self) -> None:
        super().__init__("forbidden")


def _error_body(code: str, message: str, details: object = None) -> dict:
    """Формує єдину структуру тіла відповіді з помилкою."""
    body: dict = {"error": {"code": code, "message": message}}
    if details is not None:
        body["error"]["details"] = details
    return body


def register_error_handlers(app: FastAPI) -> None:
    """Реєструє обробники винятків у застосунку FastAPI."""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        locale = resolve_locale(request.headers.get("accept-language"))
        message = translate(exc.code, locale, **exc.params)
        headers = {"WWW-Authenticate": "Bearer"} if isinstance(exc, AuthError) else None
        return JSONResponse(_error_body(exc.code, message), exc.status_code, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        locale = resolve_locale(request.headers.get("accept-language"))
        details = [{"field": ".".join(str(p) for p in err["loc"][1:]), "message": err["msg"]}
                   for err in exc.errors()]
        return JSONResponse(_error_body("validation_error", translate("validation_error", locale), details),
                            status.HTTP_422_UNPROCESSABLE_CONTENT)

    @app.exception_handler(IntegrityError)
    async def handle_integrity(request: Request, exc: IntegrityError) -> JSONResponse:
        # Остання лінія захисту: конфлікт, не виявлений перевірками в репозиторіях.
        locale = resolve_locale(request.headers.get("accept-language"))
        message = translate("integrity_error", locale)
        return JSONResponse(_error_body("integrity_error", message), status.HTTP_409_CONFLICT)
