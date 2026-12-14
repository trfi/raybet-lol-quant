from __future__ import annotations

import pytest

from backend.config import get_config_store
from backend.scheduler.adapters import clear_lol_stats_service_cache


@pytest.fixture(autouse=True)
def _isolate_oe_api_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("OE_API_URL", " ")
    monkeypatch.setenv("OE_API_KEY", " ")
    store = get_config_store()
    monkeypatch.setattr(store.settings, "oe_api_url", "")
    monkeypatch.setattr(store.settings, "oe_api_key", "")
    clear_lol_stats_service_cache()
    yield
    clear_lol_stats_service_cache()
