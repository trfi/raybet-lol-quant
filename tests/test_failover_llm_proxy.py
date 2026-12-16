"""Unit and integration tests for Multi-Proxy Failover, host:port:user:pass parsing/masking,
and Secondary LLM Provider #2 automatic failover.

Uses strictly isolated tmp_path directories/DBs, mocked HTTP clients, and RFC 5737 dummy
addresses/credentials (zero live network calls and zero access to data/ or .env).
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from backend.app.main import create_app
from backend.config import get_config_store
from backend.credentials import (
    load_llm_credentials,
    load_llm_fallback_credentials,
    load_proxy_file_entries,
)
from backend.db.engine import close_db, init_db
from backend.engine import llm_client as llm_client_mod
from backend.engine import llm_models as llm_models_mod
from backend.engine.llm_client import LlmClient
from backend.engine.llm_models import list_available_fallback_llm_models
from backend.engine.schemas import EngineMatchInput, MatchQuantitativeContext, TeamQuantitativeStats
from backend.engine.usage_tracker import AiUsageEvent, register_usage_sink, unregister_usage_sink
from backend.notifications.telegram import TelegramCommandPoller, TelegramNotifier
from backend.providers.lol_stats.cache import DiskCache, RateLimitedHttpClient
from backend.providers.raybet.client import RaybetClient
from backend.providers.raybet.models import RaybetAccountProfile
from backend.proxy_pool import (
    ProxyPoolManager,
    get_proxy_pool,
    is_proxy_error,
    mask_proxy_entry,
    normalize_proxy_entry,
    parse_proxy_list,
)
from backend.scheduler import adapters as sched_adapters

# RFC 5737 dummy proxies & synthetic secrets only
RAW_PROXY_1 = "192.0.2.10:48753:demo_user1:demo_pass1"
NORM_PROXY_1 = "http://demo_user1:demo_pass1@192.0.2.10:48753"
MASK_PROXY_1 = "http://demo_user1:****@192.0.2.10:48753"

RAW_PROXY_2 = "192.0.2.11:48754:demo_user2:p@ss:with:colon"
NORM_PROXY_2 = "http://demo_user2:p%40ss%3Awith%3Acolon@192.0.2.11:48754"
MASK_PROXY_2 = "http://demo_user2:****@192.0.2.11:48754"

SOCKS_PROXY_3 = "socks5://socks_u:socks_secret@192.0.2.12:1080"
MASK_PROXY_3 = "socks5://socks_u:****@192.0.2.12:1080"

DUMMY_BOT_TOKEN = "123456789:TEST_FAKE_TELEGRAM_TOKEN"


@pytest.fixture(autouse=True)
def _reset_caches_and_pool(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Isolate runtime settings, ProxyPoolManager, and LLM caches for every test."""
    store = get_config_store()
    s = store.settings
    saved = {
        "data_dir": s.data_dir,
        "db_path": s.db_path,
        "proxy_url": s.proxy_url,
        "proxy_urls": list(s.proxy_urls),
        "proxy_enabled": s.proxy_enabled,
        "scheduler_enabled": s.scheduler_enabled,
        "allow_live_execution": s.allow_live_execution,
        "llm_model": s.llm_model,
        "llm_fallback_enabled": s.llm_fallback_enabled,
        "llm_fallback_model": s.llm_fallback_model,
        "telegram_enabled": s.telegram_enabled,
        "telegram_bot_token": s.telegram_bot_token,
        "telegram_chat_id": s.telegram_chat_id,
    }
    for env_var in (
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "LLM_MODEL",
        "LLM_FALLBACK_BASE_URL",
        "LLM_FALLBACK_API_KEY",
        "LLM_FALLBACK_MODEL",
        "PROXY_URL",
        "PROXY_URLS",
    ):
        monkeypatch.delenv(env_var, raising=False)

    s.data_dir = tmp_path
    s.proxy_url = ""
    s.proxy_urls = []
    s.proxy_enabled = False
    s.scheduler_enabled = False
    s.allow_live_execution = False
    s.llm_model = ""
    s.llm_fallback_enabled = True
    s.llm_fallback_model = ""

    pool = get_proxy_pool()
    pool.sync_proxies([])
    pool.reset()
    llm_client_mod._LLM_CACHE.clear()
    llm_client_mod._DISAMBIG_CACHE.clear()
    llm_models_mod._MODELS_CACHE = None
    llm_models_mod._FALLBACK_MODELS_CACHE = None
    sched_adapters.clear_lol_stats_service_cache()

    yield

    pool.sync_proxies([])
    pool.reset()
    llm_client_mod._LLM_CACHE.clear()
    llm_client_mod._DISAMBIG_CACHE.clear()
    llm_models_mod._MODELS_CACHE = None
    llm_models_mod._FALLBACK_MODELS_CACHE = None
    sched_adapters.clear_lol_stats_service_cache()
    for k, v in saved.items():
        setattr(s, k, v)


@pytest_asyncio.fixture
async def isolated_api_client(tmp_path: Path):
    db_file = tmp_path / "test_failover.sqlite3"
    store = get_config_store()
    store.settings.data_dir = tmp_path
    store.settings.db_path = db_file
    store.settings.scheduler_enabled = False
    store.settings.allow_live_execution = False

    await close_db()
    await init_db(db_file)
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
    await close_db()


def _sample_match_and_ctx() -> tuple[EngineMatchInput, MatchQuantitativeContext]:
    match = EngineMatchInput(
        match_id="m_failover_1",
        tournament="LCK Spring",
        bo_format=3,
        team_a="T1",
        team_b="GEN",
        markets=[],
    )
    ctx = MatchQuantitativeContext(
        data_reliability=0.85,
        is_showmatch=False,
        team_a=TeamQuantitativeStats(team_name="T1", sample_games=20, elo=1680.0, avg_total_kills=25.4, pre_10m_kills_avg=2.8),
        team_b=TeamQuantitativeStats(team_name="GEN", sample_games=22, elo=1700.0, avg_total_kills=24.1, pre_10m_kills_avg=2.5),
    )
    return match, ctx


# ---------------------------------------------------------------------------
# 1. Proxy Normalization, Masking, Error Detection & ProxyPoolManager
# ---------------------------------------------------------------------------


def test_normalize_and_mask_proxy_formats():
    assert normalize_proxy_entry("") == ""
    assert normalize_proxy_entry("   # comment line") == ""
    assert normalize_proxy_entry(RAW_PROXY_1) == NORM_PROXY_1
    assert normalize_proxy_entry(RAW_PROXY_2) == NORM_PROXY_2
    assert normalize_proxy_entry(SOCKS_PROXY_3) == SOCKS_PROXY_3
    assert normalize_proxy_entry("demo_u:demo_p@192.0.2.15:8080") == "http://demo_u:demo_p@192.0.2.15:8080"
    assert normalize_proxy_entry("192.0.2.16:3128") == "http://192.0.2.16:3128"

    # Masking never exposes raw or encoded passwords
    masked_1 = mask_proxy_entry(RAW_PROXY_1)
    assert masked_1 == MASK_PROXY_1
    assert "demo_pass1" not in masked_1

    masked_2 = mask_proxy_entry(RAW_PROXY_2)
    assert masked_2 == MASK_PROXY_2
    assert "p@ss" not in masked_2
    assert "colon" not in masked_2

    masked_3 = mask_proxy_entry(SOCKS_PROXY_3)
    assert masked_3 == MASK_PROXY_3
    assert "socks_secret" not in masked_3

    assert mask_proxy_entry("192.0.2.16:3128") == "http://192.0.2.16:3128"


def test_parse_proxy_list_dedup_and_separators():
    raw_block = f"""
    # Primary residential proxy
    {RAW_PROXY_1}
    {RAW_PROXY_2}; {SOCKS_PROXY_3}
    {NORM_PROXY_1}
    """
    parsed = parse_proxy_list(raw_block)
    assert parsed == [NORM_PROXY_1, NORM_PROXY_2, SOCKS_PROXY_3]


def test_is_proxy_error_classification():
    assert is_proxy_error(httpx.ProxyError("proxy down")) is True
    assert is_proxy_error(httpx.ConnectError("refused")) is True
    assert is_proxy_error(httpx.ConnectTimeout("timed out")) is True
    assert is_proxy_error(httpx.ReadTimeout("read timeout")) is True
    assert is_proxy_error(httpx.RemoteProtocolError("closed")) is True
    assert is_proxy_error(TimeoutError("timeout")) is True
    assert is_proxy_error(OSError("socket reset")) is True

    req = httpx.Request("GET", "https://example.invalid")
    resp_407 = httpx.Response(407, request=req)
    assert is_proxy_error(httpx.HTTPStatusError("proxy auth", request=req, response=resp_407)) is True

    resp_500 = httpx.Response(500, request=req)
    assert is_proxy_error(httpx.HTTPStatusError("server err", request=req, response=resp_500)) is False
    assert is_proxy_error(ValueError("bad json")) is False


def test_proxy_pool_manager_failover_cooldown_and_sanitization():
    pool = ProxyPoolManager(default_cooldown_sec=300.0)
    pool.sync_proxies([RAW_PROXY_1, RAW_PROXY_2, SOCKS_PROXY_3])
    assert pool.get_active_proxy() == NORM_PROXY_1
    assert pool.get_ordered_proxies() == [NORM_PROXY_1, NORM_PROXY_2, SOCKS_PROXY_3]

    # Fail proxy #1 with an error message containing sensitive credentials
    next_proxy = pool.report_failure(
        NORM_PROXY_1,
        f"ProxyError via {NORM_PROXY_1} calling https://api.telegram.org/bot{DUMMY_BOT_TOKEN}/sendMessage Bearer sk-secret-xyz",
    )
    assert next_proxy == NORM_PROXY_2
    assert pool.get_active_proxy() == NORM_PROXY_2
    # Healthy proxies first, cooled-down proxy #1 appended as last resort
    assert pool.get_ordered_proxies() == [NORM_PROXY_2, SOCKS_PROXY_3, NORM_PROXY_1]

    status = pool.status_payload()
    assert len(status) == 3
    assert status[0]["proxy"] == MASK_PROXY_1
    assert status[0]["healthy"] is False
    assert status[0]["failure_count"] == 1
    assert status[0]["cooldown_remaining_sec"] > 0
    assert "demo_pass1" not in status[0]["last_error"]
    assert DUMMY_BOT_TOKEN not in status[0]["last_error"]
    assert "sk-secret-xyz" not in status[0]["last_error"]
    assert status[1]["is_active"] is True
    assert status[1]["healthy"] is True

    # Report success on proxy #1 recovers it
    pool.report_success(NORM_PROXY_1)
    recovered = pool.status_payload()
    assert recovered[0]["healthy"] is True
    assert recovered[0]["failure_count"] == 0
    assert recovered[0]["last_error"] == ""

    # Fail two proxies then reset()
    pool.report_failure(NORM_PROXY_1, "err1")
    pool.report_failure(NORM_PROXY_2, "err2")
    reset_rows = pool.reset()
    assert all(r["healthy"] and r["failure_count"] == 0 and r["cooldown_remaining_sec"] == 0 for r in reset_rows)
    assert reset_rows[0]["is_active"] is True


# ---------------------------------------------------------------------------
# 2. Isolated Credential Loading (data/llm-api-2.txt & proxy files)
# ---------------------------------------------------------------------------


def test_load_llm_fallback_and_proxy_files_from_tmp_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # API key files in data/ must be ignored; LLM credentials load strictly from env/settings
    (tmp_path / "llm-api.txt").write_text(
        "baseUrl=https://file-ignored.example.invalid/v1\napiKey=sk-ignored-file\nmodel=ignored\n",
        encoding="utf-8",
    )
    (tmp_path / "llm-api-2.txt").write_text(
        "BASE_URL: https://file-ignored-2.example.invalid/v1\nAPI_KEY: sk-ignored-file-2\n",
        encoding="utf-8",
    )
    (tmp_path / "rotate-proxy.txt").write_text(
        f"# backup proxies\n{RAW_PROXY_1}\nproxy_url={RAW_PROXY_2}\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("LLM_BASE_URL", "https://primary.example.invalid/v1/chat/completions/")
    monkeypatch.setenv("LLM_API_KEY", "sk-test-primary")
    monkeypatch.setenv("LLM_MODEL", "gpt-6.2-astra")
    monkeypatch.setenv("LLM_FALLBACK_BASE_URL", "https://fallback.example.invalid/v1/chat/completions")
    monkeypatch.setenv("LLM_FALLBACK_API_KEY", "sk-test-fallback")
    monkeypatch.setenv("LLM_FALLBACK_MODEL", "deepseek-reasoner")

    primary = load_llm_credentials(tmp_path)
    assert primary.is_configured is True
    assert primary.base_url == "https://primary.example.invalid/v1"
    assert primary.api_key == "sk-test-primary"
    assert primary.model == "gpt-6.2-astra"

    fb = load_llm_fallback_credentials(tmp_path)
    assert fb.is_configured is True
    assert fb.base_url == "https://fallback.example.invalid/v1"
    assert fb.api_key == "sk-test-fallback"
    assert fb.model == "deepseek-reasoner"

    proxies = load_proxy_file_entries(tmp_path)
    assert proxies == [NORM_PROXY_1, NORM_PROXY_2]


# ---------------------------------------------------------------------------
# 3. API Routes: PATCH /api/config, POST /api/system/proxies/reset, GET /api/config/llm-models
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_api_config_multi_proxy_mask_preservation_and_reset(
    isolated_api_client: AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = get_config_store()
    monkeypatch.setattr(store.settings, "llm_fallback_base_url", "https://fallback.example.invalid/v1")
    monkeypatch.setattr(store.settings, "llm_fallback_api_key", "sk-test-fallback-secret")
    monkeypatch.setattr(store.settings, "llm_fallback_model", "fallback-fast")

    # Save two host:port:user:pass proxies
    r1 = await isolated_api_client.patch(
        "/api/config",
        json={
            "proxy_enabled": True,
            "proxy_url": RAW_PROXY_1,
            "proxy_urls": [RAW_PROXY_1, RAW_PROXY_2],
            "llm_fallback_enabled": True,
            "llm_fallback_model": "fallback-custom-v2",
        },
    )
    assert r1.status_code == 200
    body1 = r1.json()
    raw_text_1 = r1.text
    assert "demo_pass1" not in raw_text_1
    assert "p@ss:with:colon" not in raw_text_1
    assert "p%40ss" not in raw_text_1
    assert "sk-test-fallback-secret" not in raw_text_1
    assert body1["proxy_url"] == MASK_PROXY_1
    assert body1["proxy_urls"] == [MASK_PROXY_1, MASK_PROXY_2]
    assert len(body1["proxy_pool_status"]) == 2
    assert body1["llm_fallback_configured"] is True
    assert body1["llm_fallback_base_url"] == "https://fallback.example.invalid/v1"
    assert body1["llm_fallback_model"] == "fallback-custom-v2"

    # Re-patch keeping masked line #1 intact, reordering, and adding proxy #3
    r2 = await isolated_api_client.patch(
        "/api/config",
        json={
            "proxy_url": MASK_PROXY_2,
            "proxy_urls": [MASK_PROXY_2, MASK_PROXY_1, SOCKS_PROXY_3],
        },
    )
    assert r2.status_code == 200
    body2 = r2.json()
    assert body2["proxy_urls"] == [MASK_PROXY_2, MASK_PROXY_1, MASK_PROXY_3]
    assert "socks_secret" not in r2.text

    # Internal store MUST preserve the real unmasked credentials!
    store = get_config_store()
    assert store.all_configured_proxies() == [NORM_PROXY_2, NORM_PROXY_1, SOCKS_PROXY_3]

    # Mark proxy #1 failed, verify cooldown in GET /api/config, then reset via API
    get_proxy_pool().report_failure(NORM_PROXY_2, f"timeout via {NORM_PROXY_2}")
    r_cfg = await isolated_api_client.get("/api/config")
    assert r_cfg.status_code == 200
    assert r_cfg.json()["proxy_pool_status"][0]["healthy"] is False
    assert "p%40ss" not in r_cfg.text

    r_reset = await isolated_api_client.post("/api/system/proxies/reset")
    assert r_reset.status_code == 200
    reset_body = r_reset.json()
    assert reset_body["status"] == "ok"
    assert all(row["healthy"] and row["failure_count"] == 0 for row in reset_body["proxy_pool_status"])


@pytest.mark.asyncio
async def test_api_llm_models_returns_primary_and_fallback_metadata(
    isolated_api_client: AsyncClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    store = get_config_store()
    monkeypatch.setattr(store.settings, "llm_base_url", "https://primary.example.invalid/v1")
    monkeypatch.setattr(store.settings, "llm_api_key", "sk-test-primary")
    monkeypatch.setattr(store.settings, "llm_model", "gpt-6.2-astra")
    monkeypatch.setattr(store.settings, "llm_fallback_base_url", "https://fallback.example.invalid/v1")
    monkeypatch.setattr(store.settings, "llm_fallback_api_key", "sk-test-fallback")
    monkeypatch.setattr(store.settings, "llm_fallback_model", "fallback-default")

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "primary.example.invalid" and request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "gpt-6.2-astra"}, {"id": "gpt-6.2-sol"}]})
        if request.url.host == "fallback.example.invalid" and request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "fallback-alt"}]})
        return httpx.Response(404)

    real_async_client = httpx.AsyncClient

    def _patched_async_client(*args: Any, **kwargs: Any):
        kwargs.pop("proxy", None)
        kwargs["transport"] = httpx.MockTransport(_mock_handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(llm_models_mod.httpx, "AsyncClient", _patched_async_client)

    resp = await isolated_api_client.get("/api/config/llm-models")
    assert resp.status_code == 200
    data = resp.json()
    assert "sk-test-primary" not in resp.text
    assert "sk-test-fallback" not in resp.text
    assert data["fallback_enabled"] is True
    assert data["fallback_configured"] is True
    assert data["fallback_base_url"] == "https://fallback.example.invalid/v1"
    assert data["fallback_current_model"] == "fallback-default"
    fb_ids = [m["id"] for m in data["fallback_available_models"]]
    # Both discovered model and configured creds.model are included
    assert "fallback-default" in fb_ids
    assert "fallback-alt" in fb_ids


# ---------------------------------------------------------------------------
# 4. Multi-Proxy Failover Across Raybet, LoL Stats, Adapters, and Telegram
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_raybet_client_multi_proxy_failover(monkeypatch: pytest.MonkeyPatch):
    store = get_config_store()
    store.settings.proxy_enabled = True
    store.settings.proxy_url = NORM_PROXY_1
    store.settings.proxy_urls = [NORM_PROXY_1, NORM_PROXY_2]
    pool = get_proxy_pool()
    pool.sync_proxies([NORM_PROXY_1, NORM_PROXY_2])

    used_proxies: list[str | None] = []
    real_async_client = httpx.AsyncClient

    def _patched_client(*args: Any, **kwargs: Any):
        proxy = kwargs.pop("proxy", None)

        def _handler(request: httpx.Request) -> httpx.Response:
            used_proxies.append(proxy)
            if proxy == NORM_PROXY_1:
                raise httpx.ProxyError(f"tunnel failed via {NORM_PROXY_1}")
            return httpx.Response(200, json={"code": 200, "result": [{"id": 70, "name": "LOL"}]})

        kwargs["transport"] = httpx.MockTransport(_handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr("backend.providers.raybet.client.httpx.AsyncClient", _patched_client)

    async with RaybetClient(proxy_url=NORM_PROXY_1) as client:
        games = await client.get_games()

    assert games == [{"id": 70, "name": "LOL"}]
    assert used_proxies == [NORM_PROXY_1, NORM_PROXY_2]
    assert pool.get_active_proxy() == NORM_PROXY_2
    status = pool.status_payload()
    assert status[0]["healthy"] is False
    assert status[0]["failure_count"] == 1
    assert "demo_pass1" not in status[0]["last_error"]
    assert status[0]["last_error_at"].endswith("Z")
    assert status[1]["healthy"] is True
    assert status[1]["is_active"] is True
    assert status[1]["last_error_at"] is None


@pytest.mark.asyncio
async def test_raybet_get_account_profile_proxy_failover(monkeypatch: pytest.MonkeyPatch):
    store = get_config_store()
    store.settings.proxy_enabled = True
    store.settings.proxy_urls = [NORM_PROXY_1, NORM_PROXY_2]
    pool = get_proxy_pool()
    pool.sync_proxies([NORM_PROXY_1, NORM_PROXY_2])

    rb = RaybetClient(proxy_url=NORM_PROXY_1)
    seen_clients: list[str | None] = []

    async def _fake_ensure_auth(client: httpx.AsyncClient) -> RaybetAccountProfile:
        # Identify proxy via rb._proxy_clients reverse lookup
        proxy_used = next((p for p, c in rb._proxy_clients.items() if c is client), None)
        seen_clients.append(proxy_used)
        if proxy_used == NORM_PROXY_1:
            raise httpx.ConnectTimeout("proxy 1 connect timeout")
        return RaybetAccountProfile(
            user_id=1, username="demo_user", balance_k=100.0, currency="VND_K", status=1
        )

    monkeypatch.setattr(rb.auth, "ensure_authenticated", _fake_ensure_auth)
    profile = await rb.get_account_profile()
    await rb.aclose()

    assert profile.username == "demo_user"
    assert profile.balance_k == 100.0
    assert seen_clients == [NORM_PROXY_1, NORM_PROXY_2]
    assert pool.get_active_proxy() == NORM_PROXY_2


@pytest.mark.asyncio
async def test_lol_stats_http_client_proxy_failover_and_adapter_singleton(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    store = get_config_store()
    store.settings.proxy_enabled = True
    store.settings.proxy_urls = [NORM_PROXY_1, NORM_PROXY_2]
    pool = get_proxy_pool()
    pool.sync_proxies([NORM_PROXY_1, NORM_PROXY_2])

    cache = DiskCache(tmp_path / "stats_cache.db")
    http_client = RateLimitedHttpClient(cache=cache, proxy_url=NORM_PROXY_1)
    tried_proxies: list[str | None] = []
    real_async_client = httpx.AsyncClient

    def _fake_build_client(proxy_url: Any = None) -> httpx.AsyncClient:
        def _handler(request: httpx.Request) -> httpx.Response:
            tried_proxies.append(proxy_url)
            if proxy_url == NORM_PROXY_1:
                return httpx.Response(407, text="Proxy Auth Required")
            return httpx.Response(200, text='{"ok": true}')

        return real_async_client(transport=httpx.MockTransport(_handler))

    monkeypatch.setattr(http_client, "build_client", _fake_build_client)
    res = await http_client.get_json(
        "https://stats.example.invalid/api",
        host_key="stats.example.invalid",
        min_interval_sec=0.0,
        cache_namespace="test_ns",
    )
    assert res == {"ok": True}
    assert tried_proxies == [NORM_PROXY_1, NORM_PROXY_2]
    assert pool.get_active_proxy() == NORM_PROXY_2
    assert http_client.proxy_url == NORM_PROXY_2

    # Verify adapter reuses single LolStatsService singleton across proxy switches
    svc1 = sched_adapters.get_lol_stats_service(proxy_url=NORM_PROXY_1)
    svc2 = sched_adapters.get_lol_stats_service(proxy_url=NORM_PROXY_2)
    assert svc1 is not None and svc1 is svc2
    assert svc2.http.proxy_url == NORM_PROXY_2


@pytest.mark.asyncio
async def test_telegram_send_and_poller_proxy_failover_no_token_leak(monkeypatch: pytest.MonkeyPatch):
    store = get_config_store()
    store.settings.proxy_enabled = True
    store.settings.proxy_urls = [NORM_PROXY_1, NORM_PROXY_2]
    store.settings.telegram_enabled = True
    store.settings.telegram_bot_token = DUMMY_BOT_TOKEN
    store.settings.telegram_chat_id = "999000111"
    pool = get_proxy_pool()
    pool.sync_proxies([NORM_PROXY_1, NORM_PROXY_2])

    tried: list[str | None] = []
    real_async_client = httpx.AsyncClient

    def _patched_tg_client(*args: Any, **kwargs: Any):
        proxy = kwargs.pop("proxy", None)

        def _handler(request: httpx.Request) -> httpx.Response:
            tried.append(proxy)
            if proxy == NORM_PROXY_1:
                raise httpx.ProxyError(f"failed {NORM_PROXY_1} for {request.url}")
            if "getUpdates" in str(request.url):
                return httpx.Response(200, json={"ok": True, "result": [{"update_id": 7}]})
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 42}})

        kwargs["transport"] = httpx.MockTransport(_handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr("backend.notifications.telegram.httpx.AsyncClient", _patched_tg_client)

    notifier = TelegramNotifier()
    ok, msg = await notifier.send_message("<b>Test</b>")
    assert ok is True
    assert tried == [NORM_PROXY_1, NORM_PROXY_2]
    assert pool.get_active_proxy() == NORM_PROXY_2

    # Ensure proxy_pool_status.last_error did NOT leak bot token or proxy password
    st = pool.status_payload()
    assert DUMMY_BOT_TOKEN not in st[0]["last_error"]
    assert "demo_pass1" not in st[0]["last_error"]

    # Reset pool so proxy #1 is tried first again for getUpdates failover
    pool.reset()
    tried.clear()
    poller = TelegramCommandPoller(notifier)
    updates = await poller._get_updates(DUMMY_BOT_TOKEN, {"timeout": 1})
    assert updates == [{"update_id": 7}]
    assert tried == [NORM_PROXY_1, NORM_PROXY_2]
    assert DUMMY_BOT_TOKEN not in pool.status_payload()[0]["last_error"]


# ---------------------------------------------------------------------------
# 5. Secondary LLM Provider #2 Automatic Failover
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_llm_evaluate_match_context_failover_with_compat_retry_and_usage(monkeypatch: pytest.MonkeyPatch):
    match, ctx = _sample_match_and_ctx()
    client = LlmClient(
        base_url="https://primary.example.invalid/v1",
        api_key="sk-test-primary",
        model="gpt-6.2-astra",
        fallback_base_url="https://fallback.example.invalid/v1",
        fallback_api_key="sk-test-fallback",
        fallback_model="deepseek-chat",
    )

    requests_log: list[tuple[str, dict[str, Any]]] = []
    real_async_client = httpx.AsyncClient

    def _patched_client(*args: Any, **kwargs: Any):
        kwargs.pop("proxy", None)

        def _handler(request: httpx.Request) -> httpx.Response:
            import json as _json

            payload = _json.loads(request.content.decode("utf-8"))
            requests_log.append((request.url.host, payload))
            if request.url.host == "primary.example.invalid":
                return httpx.Response(503, json={"error": "primary overloaded"})
            # Provider #2 rejects reasoning_effort with HTTP 400, then succeeds on compat retry!
            if "reasoning_effort" in payload:
                return httpx.Response(400, json={"error": "unsupported field reasoning_effort"})
            return httpx.Response(
                200,
                json={
                    "model": "deepseek-chat",
                    "usage": {"prompt_tokens": 500, "completion_tokens": 120, "total_tokens": 620},
                    "choices": [
                        {
                            "message": {
                                "content": '```json\n{"is_anomaly": false, "anomaly_warning_vi": "", "selections": {"sel_1": {"log_odds_delta": 0.12, "reasoning_vi": "T1 kiểm soát tốt hơn."}}}\n```'
                            }
                        }
                    ],
                },
            )

        kwargs["transport"] = httpx.MockTransport(_handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(llm_client_mod.httpx, "AsyncClient", _patched_client)

    recorded_events: list[AiUsageEvent] = []

    async def _sink(evt: AiUsageEvent) -> None:
        recorded_events.append(evt)

    register_usage_sink(_sink)
    try:
        res = await client.evaluate_match_context(
            match,
            ctx,
            [{"selection_id": "sel_1", "market_type": "match_winner", "odds": 1.75, "devig_prob": 0.55, "stat_prob": 0.65}],
        )
    finally:
        unregister_usage_sink(_sink)

    assert res.available is True
    assert res.model_used == "deepseek-chat"
    assert "sel_1" in res.market_notes
    assert res.market_notes["sel_1"].log_odds_delta == pytest.approx(0.12)
    assert "T1" in res.market_notes["sel_1"].reasoning_vi
    assert any(host == "primary.example.invalid" for host, _ in requests_log)
    fb_reqs = [p for host, p in requests_log if host == "fallback.example.invalid"]
    assert len(fb_reqs) == 2
    assert "reasoning_effort" in fb_reqs[0]
    assert "reasoning_effort" not in fb_reqs[1]
    assert len(recorded_events) == 1
    assert recorded_events[0].model == "deepseek-chat"
    assert recorded_events[0].total_tokens == 620


@pytest.mark.asyncio
async def test_llm_disambiguate_team_name_failover(monkeypatch: pytest.MonkeyPatch):
    client = LlmClient(
        base_url="https://primary.example.invalid/v1",
        api_key="sk-test-primary",
        model="gpt-6.2-astra",
        fallback_base_url="https://fallback.example.invalid/v1",
        fallback_api_key="sk-test-fallback",
        fallback_model="fallback-mini",
    )
    real_async_client = httpx.AsyncClient

    def _patched_client(*args: Any, **kwargs: Any):
        kwargs.pop("proxy", None)

        def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == "primary.example.invalid":
                raise httpx.ReadTimeout("primary timeout")
            return httpx.Response(
                200,
                json={
                    "model": "fallback-mini",
                    "usage": {"prompt_tokens": 80, "completion_tokens": 15, "total_tokens": 95},
                    "choices": [{"message": {"content": '{"matched": "Gen.G"}'}}],
                },
            )

        kwargs["transport"] = httpx.MockTransport(_handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(llm_client_mod.httpx, "AsyncClient", _patched_client)
    matched = await client.disambiguate_team_name("GEN", "LCK", ["T1", "Gen.G", "KT Rolster"])
    assert matched == "Gen.G"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("primary_ok", "fallback_ok", "expected_status", "expected_substr"),
    [
        (True, True, "healthy", "Fallback"),
        (False, True, "degraded", "Fallback"),
        (True, False, "healthy", "Fallback lỗi"),
        (False, False, "offline", "lỗi"),
    ],
)
async def test_llm_check_health_primary_and_fallback_matrix(
    monkeypatch: pytest.MonkeyPatch,
    primary_ok: bool,
    fallback_ok: bool,
    expected_status: str,
    expected_substr: str,
):
    client = LlmClient(
        base_url="https://primary.example.invalid/v1",
        api_key="sk-test-primary",
        model="gpt-6.2-astra",
        fallback_base_url="https://fallback.example.invalid/v1",
        fallback_api_key="sk-test-fallback",
        fallback_model="fallback-mini",
    )
    real_async_client = httpx.AsyncClient

    def _patched_client(*args: Any, **kwargs: Any):
        kwargs.pop("proxy", None)

        def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == "primary.example.invalid":
                if primary_ok:
                    return httpx.Response(200, json={"data": [{"id": "gpt-6.2-astra"}]})
                raise httpx.ConnectError("primary down")
            if fallback_ok:
                return httpx.Response(200, json={"data": [{"id": "fallback-mini"}]})
            raise httpx.ConnectError("fallback down")

        kwargs["transport"] = httpx.MockTransport(_handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(llm_client_mod.httpx, "AsyncClient", _patched_client)
    res = await client.check_health(force_ping=True)
    assert res.status == expected_status
    assert expected_substr in res.message


@pytest.mark.asyncio
async def test_list_available_fallback_llm_models_proxy_failover_and_model_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    store = get_config_store()
    monkeypatch.setattr(store.settings, "llm_fallback_base_url", "https://fallback.example.invalid/v1")
    monkeypatch.setattr(store.settings, "llm_fallback_api_key", "sk-test-fallback")
    monkeypatch.setattr(store.settings, "llm_fallback_model", "custom-fb-model")
    store.settings.data_dir = tmp_path
    store.settings.proxy_enabled = True
    store.settings.proxy_urls = [NORM_PROXY_1, NORM_PROXY_2]
    pool = get_proxy_pool()
    pool.sync_proxies([NORM_PROXY_1, NORM_PROXY_2])

    tried_proxies: list[str | None] = []
    real_async_client = httpx.AsyncClient

    def _patched_client(*args: Any, **kwargs: Any):
        proxy = kwargs.pop("proxy", None)

        def _handler(request: httpx.Request) -> httpx.Response:
            tried_proxies.append(proxy)
            if proxy == NORM_PROXY_1:
                raise httpx.ProxyError("proxy 1 down")
            # Even if /models returns 500, creds.model must still be returned cleanly
            return httpx.Response(500)

        kwargs["transport"] = httpx.MockTransport(_handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(llm_models_mod.httpx, "AsyncClient", _patched_client)
    models = await list_available_fallback_llm_models(proxy_url=NORM_PROXY_1, force_refresh=True)
    assert tried_proxies == [NORM_PROXY_1, NORM_PROXY_2]
    assert pool.get_active_proxy() == NORM_PROXY_2
    assert len(models) == 1
    assert models[0]["id"] == "custom-fb-model"
    assert models[0]["is_default"] is True


# ---------------------------------------------------------------------------
# 6. Per-Proxy Test & Select, LLM Provider #1/#2 Test, Single Provider Check
# ---------------------------------------------------------------------------


def test_api_select_and_test_single_proxy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from fastapi.testclient import TestClient
    from backend.app.main import app
    from backend.app.services import system_test_service as sts
    from backend.db.engine import close_db

    store = get_config_store()
    store.settings.db_path = tmp_path / "proxy_controls.sqlite3"
    store.settings.data_dir = tmp_path
    store.settings.proxy_enabled = True
    store.settings.proxy_url = NORM_PROXY_1
    store.settings.proxy_urls = [NORM_PROXY_1, NORM_PROXY_2]
    pool = get_proxy_pool()
    pool.sync_proxies([NORM_PROXY_1, NORM_PROXY_2])

    async def _fake_health(*args: Any, **kwargs: Any):
        from backend.scheduler.events import ProviderHealth
        return (
            {"username": "demo", "balance_k": 100.0, "session_valid": True, "last_synced_at": "2026-12-10T00:00:00Z"},
            {
                "raybet": ProviderHealth("healthy", 10, "OK", "2026-12-10T00:00:00Z"),
                "lol_stats": ProviderHealth("healthy", 10, "OK", "2026-12-10T00:00:00Z"),
                "jev": ProviderHealth("healthy", 10, "OK", "2026-12-10T00:00:00Z"),
                "llm": ProviderHealth("healthy", 10, "OK", "2026-12-10T00:00:00Z"),
            },
        )

    monkeypatch.setattr("backend.app.main.check_all_providers_health", _fake_health)

    real_async_client = httpx.AsyncClient

    def _patched_probe_client(*args: Any, **kwargs: Any):
        proxy = kwargs.pop("proxy", None)

        def _handler(request: httpx.Request) -> httpx.Response:
            if proxy == NORM_PROXY_1:
                return httpx.Response(200, json={"ip": "192.0.2.10"})
            raise httpx.ProxyError(f"failed via {NORM_PROXY_2}")

        kwargs["transport"] = httpx.MockTransport(_handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(sts.httpx, "AsyncClient", _patched_probe_client)

    with TestClient(app) as client:
        # Select proxy #2 (index 1)
        r_sel = client.post("/api/system/proxies/1/select")
        assert r_sel.status_code == 200
        sel_body = r_sel.json()
        assert sel_body["active_index"] == 1
        assert "demo_pass2" not in sel_body["active_proxy"]
        assert sel_body["proxy_pool_status"][1]["is_active"] is True
        assert sel_body["proxy_pool_status"][0]["is_active"] is False

        # Testing backup proxy #1 (index 0) succeeds without hijacking active index 1
        r_ok = client.post("/api/system/proxies/0/test")
        assert r_ok.status_code == 200
        ok_body = r_ok.json()
        assert ok_body["ok"] is True
        assert ok_body["exit_ip"] == "192.0.2.10"
        assert "demo_pass1" not in ok_body["proxy"]
        assert ok_body["proxy_pool_status"][1]["is_active"] is True
        lt0 = ok_body["proxy_pool_status"][0]["last_test"]
        assert lt0 is not None
        assert lt0["ok"] is True
        assert lt0["exit_ip"] == "192.0.2.10"
        assert isinstance(lt0["latency_ms"], int)
        assert lt0["tested_at"].endswith("Z")

        # Testing active proxy #2 (index 1) fails -> marks cooldown, masks password, advances active to #1
        r_fail = client.post("/api/system/proxies/1/test")
        assert r_fail.status_code == 200
        fail_body = r_fail.json()
        assert fail_body["ok"] is False
        assert "demo_pass2" not in fail_body["message"]
        assert fail_body["proxy_pool_status"][1]["healthy"] is False
        assert fail_body["proxy_pool_status"][0]["is_active"] is True
        lt1 = fail_body["proxy_pool_status"][1]["last_test"]
        assert lt1 is not None
        assert lt1["ok"] is False
        assert "demo_pass2" not in lt1["error"]
        assert lt1["tested_at"].endswith("Z")

        # Out-of-range index returns 404
        assert client.post("/api/system/proxies/9/select").status_code == 404
        assert client.post("/api/system/proxies/9/test").status_code == 404

    # Simulate restart: wipe in-memory pool states and verify last_test reloads from SQLite
    pool.sync_proxies([])
    with TestClient(app) as client:
        cfg_body = client.get("/api/config").json()
        reloaded = cfg_body["proxy_pool_status"]
        assert reloaded[0]["last_test"]["ok"] is True
        assert reloaded[0]["last_test"]["exit_ip"] == "192.0.2.10"
        assert reloaded[1]["last_test"]["ok"] is False
        assert "demo_pass2" not in reloaded[1]["last_test"]["error"]

    asyncio.run(close_db())


def test_api_llm_provider_test_primary_and_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from fastapi.testclient import TestClient
    from backend.app.main import app
    from backend.db.engine import close_db

    store = get_config_store()
    monkeypatch.setattr(store.settings, "llm_base_url", "https://primary.example.invalid/v1")
    monkeypatch.setattr(store.settings, "llm_api_key", "sk-test-primary")
    monkeypatch.setattr(store.settings, "llm_model", "gpt-6.2-sol")
    monkeypatch.setattr(store.settings, "llm_fallback_base_url", "https://fallback.example.invalid/v1")
    monkeypatch.setattr(store.settings, "llm_fallback_api_key", "sk-test-fallback")
    monkeypatch.setattr(store.settings, "llm_fallback_model", "gemini-4-hydrogen")
    store.settings.db_path = tmp_path / "llm_test.sqlite3"
    store.settings.data_dir = tmp_path
    store.settings.proxy_enabled = False
    store.settings.llm_fallback_enabled = False  # Still testable even when toggle is off

    async def _fake_health(*args: Any, **kwargs: Any):
        from backend.scheduler.events import ProviderHealth
        return (
            {"username": "demo", "balance_k": 100.0, "session_valid": True, "last_synced_at": "2026-12-10T00:00:00Z"},
            {
                "raybet": ProviderHealth("healthy", 10, "OK", "2026-12-10T00:00:00Z"),
                "lol_stats": ProviderHealth("healthy", 10, "OK", "2026-12-10T00:00:00Z"),
                "jev": ProviderHealth("healthy", 10, "OK", "2026-12-10T00:00:00Z"),
                "llm": ProviderHealth("healthy", 10, "OK", "2026-12-10T00:00:00Z"),
            },
        )

    monkeypatch.setattr("backend.app.main.check_all_providers_health", _fake_health)

    real_async_client = httpx.AsyncClient

    def _patched_llm_client(*args: Any, **kwargs: Any):
        kwargs.pop("proxy", None)

        def _handler(request: httpx.Request) -> httpx.Response:
            import json as _json

            payload = _json.loads(request.content.decode("utf-8"))
            if request.url.host == "primary.example.invalid":
                return httpx.Response(
                    200,
                    json={
                        "model": payload["model"],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                        "choices": [{"message": {"content": '{"ok": true}'}}],
                    },
                )
            return httpx.Response(502, json={"error": {"message": "upstream gateway error"}})

        kwargs["transport"] = httpx.MockTransport(_handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(llm_client_mod.httpx, "AsyncClient", _patched_llm_client)

    with TestClient(app) as client:
        r1 = client.post("/api/system/llm/test", json={"provider": "primary", "model": "gpt-6.2-astra"})
        assert r1.status_code == 200
        b1 = r1.json()
        assert b1["ok"] is True
        assert b1["provider_slot"] == "primary"
        assert b1["resolved_model"] == "gpt-6.2-astra"

        r2 = client.post("/api/system/llm/test", json={"provider": "fallback", "model": "gemini-4-hydrogen"})
        assert r2.status_code == 200
        b2 = r2.json()
        assert b2["ok"] is False
        assert b2["provider_slot"] == "fallback"
        assert b2["status_code"] == 502
        assert "upstream gateway error" in b2["message"]

    asyncio.run(close_db())


def test_api_check_single_provider_individually(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from fastapi.testclient import TestClient
    from backend.app.main import app
    from backend.app.services import system_test_service as sts
    from backend.db.engine import close_db
    from backend.scheduler.events import ProviderHealth

    store = get_config_store()
    store.settings.db_path = tmp_path / "single_provider.sqlite3"
    store.settings.data_dir = tmp_path
    store.settings.proxy_enabled = False

    async def _fake_all_health(*args: Any, **kwargs: Any):
        return (
            {"username": "demo", "balance_k": 100.0, "session_valid": True, "last_synced_at": "2026-12-10T00:00:00Z"},
            {
                "raybet": ProviderHealth("healthy", 10, "Init RB", "2026-12-10T00:00:00Z"),
                "lol_stats": ProviderHealth("healthy", 10, "Init Stats", "2026-12-10T00:00:00Z"),
                "jev": ProviderHealth("healthy", 10, "Init Jev", "2026-12-10T00:00:00Z"),
                "llm": ProviderHealth("degraded", 10, "Init LLM", "2026-12-10T00:00:00Z"),
            },
        )

    called_providers: list[str] = []

    async def _fake_single_health(name: str, *, force_ai_ping: bool = True):
        called_providers.append(name)
        if name == "raybet":
            return (
                {"username": "truongfiu", "balance_k": 250.5, "session_valid": True, "last_synced_at": "2026-12-10T01:00:00Z"},
                ProviderHealth("healthy", 180, "Raybet refreshed individually", "2026-12-10T01:00:00Z"),
            )
        return None, ProviderHealth("healthy", 95, f"{name} checked solo", "2026-12-10T01:00:00Z")

    monkeypatch.setattr("backend.app.main.check_all_providers_health", _fake_all_health)
    monkeypatch.setattr(sts, "check_single_provider_health", _fake_single_health)

    with TestClient(app) as client:
        r_llm = client.post("/api/system/providers/llm/check")
        assert r_llm.status_code == 200
        body_llm = r_llm.json()
        assert body_llm["provider"] == "llm"
        assert body_llm["health"]["status"] == "healthy"
        assert body_llm["health"]["message"] == "llm checked solo"
        assert body_llm["providers"]["raybet"]["message"] == "Init RB"

        r_rb = client.post("/api/system/providers/raybet/check")
        assert r_rb.status_code == 200
        body_rb = r_rb.json()
        assert body_rb["account"]["balance_k"] == 250.5
        assert body_rb["health"]["message"] == "Raybet refreshed individually"

        assert client.post("/api/system/providers/unknown/check").status_code == 400
        assert called_providers == ["llm", "raybet"]

    asyncio.run(close_db())


@pytest.mark.asyncio
async def test_probe_ai_provider_llm_accepts_force_ping(monkeypatch: pytest.MonkeyPatch):
    from backend.scheduler.adapters import check_single_provider_health

    client = LlmClient(
        base_url="https://primary.example.invalid/v1",
        api_key="sk-test-primary",
        model="gpt-6.2-astra",
        fallback_base_url="",
        fallback_api_key="",
    )

    class _DummyEngine:
        llm = client

    real_async_client = httpx.AsyncClient

    def _patched_client(*args: Any, **kwargs: Any):
        kwargs.pop("proxy", None)
        kwargs["transport"] = httpx.MockTransport(
            lambda _req: httpx.Response(200, json={"data": [{"id": "gpt-6.2-astra"}]})
        )
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(llm_client_mod.httpx, "AsyncClient", _patched_client)
    monkeypatch.setattr("backend.engine.get_engine", lambda: _DummyEngine())

    acct, health = await check_single_provider_health("llm", force_ai_ping=True)
    assert acct is None
    assert health.status == "healthy"
    assert "gpt-6.2-astra" in health.message
