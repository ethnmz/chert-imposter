"""Tests for the FastAPI entrypoint and settings (CHE-19)."""

import sys
import types
from pathlib import Path

from fastapi import APIRouter
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import ROUTER_PACKAGES, create_app


def fake_package(name: str, router: object) -> types.ModuleType:
    module = types.ModuleType(name)
    module.router = router
    return module


def test_healthz_reports_unwired_packages(monkeypatch):
    for name in ROUTER_PACKAGES:
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))

    response = TestClient(create_app(Settings())).get("/healthz")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "modules": {"imessage": False, "facetime": False},
    }


def test_package_router_is_mounted_under_its_name(monkeypatch):
    router = APIRouter()

    @router.post("/webhook")
    def webhook() -> dict:
        return {"received": True}

    monkeypatch.setitem(sys.modules, "imessage", fake_package("imessage", router))
    monkeypatch.setitem(sys.modules, "facetime", types.ModuleType("facetime"))
    client = TestClient(create_app(Settings()))

    assert client.post("/imessage/webhook").json() == {"received": True}
    assert client.get("/healthz").json()["modules"] == {"imessage": True, "facetime": False}


def test_non_router_attribute_is_not_mounted(monkeypatch):
    monkeypatch.setitem(sys.modules, "imessage", fake_package("imessage", "not a router"))
    monkeypatch.setitem(sys.modules, "facetime", types.ModuleType("facetime"))

    modules = TestClient(create_app(Settings())).get("/healthz").json()["modules"]

    assert modules == {"imessage": False, "facetime": False}


def test_settings_missing_lists_unset_variables():
    settings = Settings(anthropic_api_key="key", livekit_url="wss://example")

    missing = settings.missing()

    assert "ANTHROPIC_API_KEY" not in missing
    assert "LIVEKIT_URL" not in missing
    assert "CHERT_SIGNING_SECRET" in missing
    assert len(missing) == len(Settings.model_fields) - 2


def test_settings_from_env_reads_environment(monkeypatch):
    monkeypatch.setenv("CHERT_TENANT_SLUG", "test-tenant")

    assert Settings.from_env().chert_tenant_slug == "test-tenant"


def test_settings_fields_match_env_example():
    example = Path(__file__).parent.parent / ".env.example"
    names = {
        line.split("=")[0]
        for line in example.read_text().splitlines()
        if "=" in line and not line.startswith("#")
    }

    assert names == {name.upper() for name in Settings.model_fields}
