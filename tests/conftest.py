from __future__ import annotations

import pytest

from backend.config import get_config_store
from backend.engine import reset_engine
from backend.engine import jev_client as jev_mod
from backend.engine import jev_disambiguation as disambig_mod
from backend.engine import jev_transport as transport_mod
from backend.scheduler.adapters import clear_lol_stats_service_cache


@pytest.fixture(autouse=True)
def _isolate_env(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("OE_API_URL", " ")
    monkeypatch.setenv("OE_API_KEY", " ")
    store = get_config_store()
    monkeypatch.setattr(store.settings, "oe_api_url", "")
    monkeypatch.setattr(store.settings, "oe_api_key", "")
    if "live" not in request.keywords:
        monkeypatch.setenv("GEMINI_API_KEY", " ")
        monkeypatch.setenv("GEMINI_DECISION_BASE_URL", "https://generativelanguage.googleapis.com")
        monkeypatch.setenv("GEMINI_DECISION_MODEL", "gemini-decision-2")
        monkeypatch.setenv("LLM_BASE_URL", " ")
        monkeypatch.setenv("LLM_API_KEY", " ")
        monkeypatch.setenv("LLM_FALLBACK_BASE_URL", " ")
        monkeypatch.setenv("LLM_FALLBACK_API_KEY", " ")
        monkeypatch.setattr(store.settings, "gemini_api_key", "")
        monkeypatch.setattr(store.settings, "gemini_decision_base_url", "https://generativelanguage.googleapis.com")
        monkeypatch.setattr(store.settings, "gemini_decision_model", "gemini-decision-2")
        monkeypatch.setattr(store.settings, "llm_base_url", "")
        monkeypatch.setattr(store.settings, "llm_api_key", "")
        monkeypatch.setattr(store.settings, "llm_fallback_base_url", "")
        monkeypatch.setattr(store.settings, "llm_fallback_api_key", "")
    reset_engine()
    jev_mod._CACHE.clear()
    disambig_mod.clear_disambiguation_cache()
    transport_mod.reset_rate_limiter()
    clear_lol_stats_service_cache()
    yield
    reset_engine()
    jev_mod._CACHE.clear()
    disambig_mod.clear_disambiguation_cache()
    transport_mod.reset_rate_limiter()
    clear_lol_stats_service_cache()
