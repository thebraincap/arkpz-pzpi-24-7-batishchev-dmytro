"""Точка входу серверної частини DeskPick."""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import admin, auth, device, inspection, orders, planning, products, robots, tasks, users, warehouses
from app.core.config import settings
from app.core.errors import register_error_handlers


def create_app() -> FastAPI:
    """Створює та налаштовує застосунок FastAPI."""
    app = FastAPI(title=settings.app_name, version="0.5.0",
                  description="REST API програмної системи комплектування складських замовлень "
                              "настільним роботом (DeskPick).")
    app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins),
                       allow_methods=["*"], allow_headers=["*"])
    register_error_handlers(app)
    for module in (auth, users, warehouses, products, orders, robots, tasks, planning, inspection, device, admin):
        app.include_router(module.router, prefix=settings.api_prefix)
    app.include_router(admin.privacy_router, prefix=settings.api_prefix)

    @app.get("/health", tags=["Service"], summary="Перевірка стану сервера")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
