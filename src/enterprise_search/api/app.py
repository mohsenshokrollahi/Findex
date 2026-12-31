"""The FastAPI application."""
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI

from enterprise_search.api.container import Container
from enterprise_search.api.deps import publish_after
from enterprise_search.api.middleware import SecurityMiddleware
from enterprise_search.api.routers import admin, health, security, user
from enterprise_search.common.errors import install_error_handlers


def create_app(container: Container | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if container is None:
            from enterprise_search.api.wiring import build_container
            from enterprise_search.common.logging import configure_logging
            from enterprise_search.settings.config import get_settings

            s = get_settings()
            configure_logging(s.log_level)
            app.state.container = build_container(s)
            app.state.container.uploads.recover()
        yield

    app = FastAPI(title="Findex", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    if container is not None:
        app.state.container = container
    install_error_handlers(app)
    app.include_router(health.router)
    app.include_router(user.router, prefix="/api/v1")
    for r in (admin.router, security.router):
        app.include_router(r, prefix="/api/v1", dependencies=[Depends(publish_after)])
    app.add_middleware(SecurityMiddleware)
    return app
