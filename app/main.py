"""App entrypoint (CHE-19). Run with: uvicorn app.main:app --reload"""

import importlib
import logging

from fastapi import APIRouter, FastAPI

from app.config import Settings

logger = logging.getLogger(__name__)

# A package plugs its HTTP routes into the app by exposing a module-level
# `router` (a fastapi.APIRouter). It is mounted under /<package name>.
# `game` is a plain library with no routes, so it is not listed.
ROUTER_PACKAGES = ("imessage", "facetime")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(title="chert-imposter")
    app.state.settings = settings

    wired: dict[str, bool] = {}
    for name in ROUTER_PACKAGES:
        # A package that fails to import should crash startup, not be skipped.
        router = getattr(importlib.import_module(name), "router", None)
        wired[name] = isinstance(router, APIRouter)
        if wired[name]:
            app.include_router(router, prefix=f"/{name}")

    if missing := settings.missing():
        logger.warning("Unset environment variables: %s", ", ".join(missing))

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok", "modules": wired}

    return app


app = create_app()
