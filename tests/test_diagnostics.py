"""Tests for GET /api/diagnostics/daily-review and SchedulerManager.next_run_at refresh."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from apscheduler.events import EVENT_JOB_EXECUTED, JobExecutionEvent
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, event

from backend.app.main import create_app
from backend.app.services.diagnostics_service import (
    get_daily_review_diagnostics,
    scrub_sensitive_text,
)
from backend.config import get_config_store
from backend.db.engine import close_db, get_engine, get_session, init_db
from backend.db.models import (
    AppSettingRecord,
    AutoBetDecisionRecord,
    BetLedgerRecord,
    MarketSnapshotRecord,
    PipelineRunRecord,
    PredictionRecord,
)
from backend.scheduler.events import ProviderHealth, get_event_bus
from backend.scheduler.pipeline import SchedulerManager


@pytest_asyncio.fixture
async def diag_client(tmp_path: Path):
    from backend.proxy_pool import get_proxy_pool

    db_file = tmp_path / "test_diagnostics.sqlite3"
    store = get_config_store()
    old_db = store.settings.db_path
    old_sched = store.settings.scheduler_enabled
    old_live = store.settings.allow_live_execution
    old_pwd = store.settings.dashboard_password
    old_proxy_url = store.settings.proxy_url
    old_proxy_urls = list(store.settings.proxy_urls)
    old_proxy_enabled = store.settings.proxy_enabled
    old_scan_interval = store.settings.scan_interval_minutes

    store.settings.db_path = db_file
    store.settings.scheduler_enabled = False
    store.settings.allow_live_execution = False
    store.settings.dashboard_password = ""
    store.settings.proxy_url = ""
    store.settings.proxy_urls = []
    store.settings.proxy_enabled = False
    get_proxy_pool().sync_proxies([])
    get_proxy_pool().reset()

    await close_db()
    await init_db(db_file)
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client

    await close_db()
    store.settings.db_path = old_db
    store.settings.scheduler_enabled = old_sched
    store.settings.allow_live_execution = old_live
    store.settings.dashboard_password = old_pwd
    store.settings.proxy_url = old_proxy_url
    store.settings.proxy_urls = old_proxy_urls
    store.settings.proxy_enabled = old_proxy_enabled
    store.settings.scan_interval_minutes = old_scan_interval
    get_proxy_pool().sync_proxies([])
    get_proxy_pool().reset()


@pytest.mark.asyncio
async def test_diagnostics_window_days_validation_and_empty_db(diag_client: AsyncClient) -> None:
    res = await diag_client.get("/api/diagnostics/daily-review")
    assert res.status_code == 200
    body = res.json()
    assert body["window_days"] == 30
    assert body["generated_at"].endswith("Z")
    assert body["pipeline_runs_24h"] == {
        "total": 0,
        "completed": 0,
        "failed": 0,
        "running": 0,
        "avg_duration_sec": None,
        "recent_errors": [],
    }
    assert body["autobet_decisions_24h"] == {
        "total": 0,
        "by_outcome": {"placed": 0, "skipped": 0, "blocked": 0},
        "top_skip_block_reasons": [],
    }
    assert body["market_snapshots_stats"] == {
        "total_rows": 0,
        "rows_24h": 0,
        "opening_count": 0,
        "closing_count": 0,
    }
    assert "unmodelable_markets_sample" not in body
    assert body["actionable_unmodeled_markets"] == []
    assert body["bets_totals"] == {
        "live": {"total": 0, "settled": 0, "pending": 0, "won": 0, "lost": 0, "void": 0},
        "dry_run": {"total": 0, "settled": 0, "pending": 0, "won": 0, "lost": 0, "void": 0},
        "all": {"total": 0, "settled": 0, "pending": 0},
    }

    assert (await diag_client.get("/api/diagnostics/daily-review?days=1")).status_code == 200
    assert (await diag_client.get("/api/diagnostics/daily-review?days=90")).status_code == 200
    assert (await diag_client.get("/api/diagnostics/daily-review?days=0")).status_code == 422
    assert (await diag_client.get("/api/diagnostics/daily-review?days=91")).status_code == 422

    async with get_session() as session:
        low = await get_daily_review_diagnostics(session, days=-5)
        high = await get_daily_review_diagnostics(session, days=365)
        assert low["window_days"] == 1
        assert high["window_days"] == 90


@pytest.mark.asyncio
async def test_diagnostics_pipeline_runs_24h_and_error_scrubbing(diag_client: AsyncClient) -> None:
    now = datetime.now(timezone.utc)
    secret_url_pw = "UltraSecretProxyPw@99"
    secret_bare_pw = "BareProxySecret42"
    secret_bot_tok = "99887766:AAH_super_secret_bot_token"
    secret_bearer = "eyJhbGciOiJIUzI1NiJ9.secretpayload.sig"
    secret_query = "sk-live-query-secret-999"

    async with get_session() as session:
        # 2 completed runs in 24h: durations 10s and 20s
        session.add(
            PipelineRunRecord(
                run_id="run_ok_1",
                status="completed",
                started_at=now - timedelta(hours=3),
                finished_at=now - timedelta(hours=3) + timedelta(seconds=10),
            )
        )
        session.add(
            PipelineRunRecord(
                run_id="run_ok_2",
                status="completed",
                started_at=now - timedelta(hours=2),
                finished_at=now - timedelta(hours=2) + timedelta(seconds=20),
            )
        )
        # 1 running run (no finished_at)
        session.add(
            PipelineRunRecord(
                run_id="run_active",
                status="running",
                started_at=now - timedelta(minutes=2),
                finished_at=None,
            )
        )
        # 12 failed runs in 24h (duration 30s each) to test top-10 newest cap + secret scrubbing
        for idx in range(12):
            started = now - timedelta(minutes=60 - idx * 4)
            msg = (
                f"err#{idx} proxy=http://puser:{secret_url_pw}@192.0.2.10:8080 "
                f"bare=192.0.2.11:9000:u2:{secret_bare_pw} "
                f"tg=https://api.telegram.org/bot{secret_bot_tok}/sendMessage "
                f"Authorization: Bearer {secret_bearer} "
                f"url=https://api.example.invalid/v1?api_key={secret_query}&ok=1"
            )
            session.add(
                PipelineRunRecord(
                    run_id=f"run_fail_{idx:02d}",
                    status="failed",
                    error_message=msg,
                    started_at=started,
                    finished_at=started + timedelta(seconds=30),
                )
            )
        # 1 old run (>24h ago) that must be excluded
        session.add(
            PipelineRunRecord(
                run_id="run_old_excluded",
                status="failed",
                error_message="old failure",
                started_at=now - timedelta(hours=30),
                finished_at=now - timedelta(hours=30) + timedelta(seconds=100),
            )
        )

    res = await diag_client.get("/api/diagnostics/daily-review")
    assert res.status_code == 200
    raw_text = res.text
    for leaked in (secret_url_pw, secret_bare_pw, secret_bot_tok, secret_bearer, secret_query):
        assert leaked not in raw_text

    pr = res.json()["pipeline_runs_24h"]
    assert pr["total"] == 15
    assert pr["completed"] == 2
    assert pr["failed"] == 12
    assert pr["running"] == 1
    # Average over 14 finished runs: (10 + 20 + 12*30) / 14 = 390 / 14 = 27.86
    assert pr["avg_duration_sec"] == round(390 / 14, 2)
    assert len(pr["recent_errors"]) == 10
    # Newest first: run_fail_11 down to run_fail_02
    assert pr["recent_errors"][0]["run_id"] == "run_fail_11"
    assert pr["recent_errors"][-1]["run_id"] == "run_fail_02"
    newest_err = pr["recent_errors"][0]["error_message"]
    assert "http://puser:****@192.0.2.10:8080" in newest_err
    assert "192.0.2.11:9000:u2:****" in newest_err
    assert "/bot****/sendMessage" in newest_err
    assert "Bearer ****" in newest_err
    assert "api_key=****&ok=1" in newest_err

    # Direct unit test of scrub_sensitive_text truncation
    long_msg = "x" * 700
    assert len(scrub_sensitive_text(long_msg, max_len=500)) == 500


@pytest.mark.asyncio
async def test_diagnostics_autobet_decisions_over_40_and_top_15_reasons(diag_client: AsyncClient) -> None:
    now = datetime.now(timezone.utc)
    secret_tok = "Bearer super_secret_decision_token"

    async with get_session() as session:
        # 5 placed decisions in 24h (excluded from top_skip_block_reasons)
        for i in range(5):
            session.add(
                AutoBetDecisionRecord(
                    timestamp=now - timedelta(minutes=i + 1),
                    match_id=f"m_p_{i}",
                    outcome="placed",
                    reason_vi="Đã đặt kèo thành công",
                )
            )
        # 18 distinct skipped reasons with varying counts (total > 40 rows)
        # Reason 0 gets 4 rows, reason 1 gets 3 rows, reasons 2..17 get 2 rows each => 4 + 3 + 32 = 39 skipped
        for r_idx in range(18):
            count = 4 if r_idx == 0 else (3 if r_idx == 1 else 2)
            reason_text = (
                f"Skip reason {r_idx:02d} {secret_tok}" if r_idx == 0 else f"Skip reason {r_idx:02d}"
            )
            for c in range(count):
                session.add(
                    AutoBetDecisionRecord(
                        timestamp=now - timedelta(hours=1, minutes=r_idx * 2 + c),
                        match_id=f"m_s_{r_idx}_{c}",
                        outcome="skipped",
                        reason_vi=reason_text,
                    )
                )
        # 3 distinct blocked reasons: counts 5, 3, 1 => 9 blocked (total 24h = 5 + 39 + 9 = 53 > 40)
        for b_idx, cnt in enumerate((5, 3, 1)):
            for c in range(cnt):
                session.add(
                    AutoBetDecisionRecord(
                        timestamp=now - timedelta(hours=2, minutes=b_idx * 5 + c),
                        match_id=f"m_b_{b_idx}_{c}",
                        outcome="blocked",
                        reason_vi=f"Blocked reason {b_idx:02d}",
                    )
                )
        # Old decisions (>24h ago) excluded
        for i in range(6):
            session.add(
                AutoBetDecisionRecord(
                    timestamp=now - timedelta(hours=36),
                    match_id=f"m_old_{i}",
                    outcome="blocked",
                    reason_vi="Old blocked reason",
                )
            )

    res = await diag_client.get("/api/diagnostics/daily-review")
    assert res.status_code == 200
    assert "super_secret_decision_token" not in res.text

    ab = res.json()["autobet_decisions_24h"]
    assert ab["total"] == 53
    assert ab["by_outcome"]["placed"] == 5
    assert ab["by_outcome"]["skipped"] == 39
    assert ab["by_outcome"]["blocked"] == 9

    top_reasons = ab["top_skip_block_reasons"]
    assert len(top_reasons) == 15
    assert all(item["outcome"] in {"skipped", "blocked"} for item in top_reasons)
    # Highest count first: Blocked reason 00 (5), then Skip reason 00 (4)
    assert top_reasons[0] == {"reason_vi": "Blocked reason 00", "count": 5, "outcome": "blocked"}
    assert top_reasons[1]["count"] == 4
    assert top_reasons[1]["outcome"] == "skipped"
    assert "Bearer ****" in top_reasons[1]["reason_vi"]
    # Counts are monotonically non-increasing
    counts = [item["count"] for item in top_reasons]
    assert counts == sorted(counts, reverse=True)


@pytest.mark.asyncio
async def test_diagnostics_market_snapshots_and_unmodelable_markets(diag_client: AsyncClient) -> None:
    now = datetime.now(timezone.utc)

    async with get_session() as session:
        # 4 snapshots within 24h: 2 opening, 1 closing, 1 regular
        session.add_all(
            [
                MarketSnapshotRecord(
                    match_id="m1", selection_id="s1", decimal_odds=1.8,
                    is_opening=True, is_closing=False, captured_at=now - timedelta(hours=1),
                ),
                MarketSnapshotRecord(
                    match_id="m1", selection_id="s2", decimal_odds=1.9,
                    is_opening=True, is_closing=False, captured_at=now - timedelta(hours=2),
                ),
                MarketSnapshotRecord(
                    match_id="m1", selection_id="s1", decimal_odds=1.75,
                    is_opening=False, is_closing=True, captured_at=now - timedelta(minutes=30),
                ),
                MarketSnapshotRecord(
                    match_id="m1", selection_id="s2", decimal_odds=1.88,
                    is_opening=False, is_closing=False, captured_at=now - timedelta(minutes=15),
                ),
                # 3 older snapshots (>24h): 1 opening, 1 closing, 1 regular
                MarketSnapshotRecord(
                    match_id="m0", selection_id="s0", decimal_odds=2.0,
                    is_opening=True, is_closing=False, captured_at=now - timedelta(days=3),
                ),
                MarketSnapshotRecord(
                    match_id="m0", selection_id="s0", decimal_odds=1.95,
                    is_opening=False, is_closing=True, captured_at=now - timedelta(days=2),
                ),
                MarketSnapshotRecord(
                    match_id="m0", selection_id="s9", decimal_odds=1.85,
                    is_opening=False, is_closing=False, captured_at=now - timedelta(days=2),
                ),
            ]
        )

        # 23 distinct unmodelable (stat_prob=None) market pairs to verify top-20 cap & ordering
        for idx in range(23):
            repeat = 5 if idx == 0 else (4 if idx == 1 else (3 if idx == 2 else 1))
            for r in range(repeat):
                session.add(
                    PredictionRecord(
                        signal_id=f"sig_unmod_{idx}_{r}",
                        match_id="m1",
                        selection_id=f"sel_{idx}_{r}",
                        market_type=f"exotic_type_{idx:02d}",
                        market_name_vi=f"Kèo lạ {idx:02d}",
                        stat_prob=None,
                    )
                )
        # Modeled predictions (stat_prob NOT NULL) must be excluded
        for i in range(10):
            session.add(
                PredictionRecord(
                    signal_id=f"sig_mod_{i}",
                    match_id="m1",
                    selection_id=f"sel_mod_{i}",
                    market_type="match_winner",
                    market_name_vi="Đội thắng",
                    stat_prob=0.65,
                )
            )

    res = await diag_client.get("/api/diagnostics/daily-review")
    assert res.status_code == 200
    body = res.json()

    snap = body["market_snapshots_stats"]
    assert snap == {
        "total_rows": 7,
        "rows_24h": 4,
        "opening_count": 3,
        "closing_count": 2,
    }

    unmod = body["actionable_unmodeled_markets"]
    assert len(unmod) == 20
    assert unmod[0] == {"market_type": "exotic_type_00", "market_name_vi": "Kèo lạ 00", "count": 5}
    assert unmod[1] == {"market_type": "exotic_type_01", "market_name_vi": "Kèo lạ 01", "count": 4}
    assert unmod[2] == {"market_type": "exotic_type_02", "market_name_vi": "Kèo lạ 02", "count": 3}
    assert all(item["market_type"] != "match_winner" for item in unmod)


@pytest.mark.asyncio
async def test_diagnostics_bets_totals_unbounded_over_200_and_window_filter(
    diag_client: AsyncClient,
) -> None:
    now = datetime.now(timezone.utc)

    async with get_session() as session:
        rows: list[BetLedgerRecord] = []
        # 240 dry_run bets inside 30d: 120 won, 60 lost, 10 void, 50 pending
        for i in range(120):
            rows.append(
                BetLedgerRecord(
                    bet_id=f"bet_dr_w_{i}", match_id="m1", mode="dry_run", status="won",
                    stake_k=20.0, placed_at=now - timedelta(days=1),
                )
            )
        for i in range(60):
            rows.append(
                BetLedgerRecord(
                    bet_id=f"bet_dr_l_{i}", match_id="m1", mode="dry_run", status="lost",
                    stake_k=20.0, placed_at=now - timedelta(days=2),
                )
            )
        for i in range(10):
            rows.append(
                BetLedgerRecord(
                    bet_id=f"bet_dr_v_{i}", match_id="m1", mode="dry_run", status="void",
                    stake_k=20.0, placed_at=now - timedelta(days=3),
                )
            )
        for i in range(50):
            rows.append(
                BetLedgerRecord(
                    bet_id=f"bet_dr_p_{i}", match_id="m1", mode="dry_run", status="pending",
                    stake_k=20.0, placed_at=now - timedelta(hours=5),
                )
            )
        # 15 cancelled dry_run bets inside 30d (MUST be excluded)
        for i in range(15):
            rows.append(
                BetLedgerRecord(
                    bet_id=f"bet_dr_c_{i}", match_id="m1", mode="dry_run", status="cancelled",
                    stake_k=20.0, placed_at=now - timedelta(hours=2),
                )
            )
        # 35 live bets inside 30d: 20 won, 8 lost, 2 void, 5 pending
        for i in range(20):
            rows.append(
                BetLedgerRecord(
                    bet_id=f"bet_lv_w_{i}", match_id="m2", mode="live", status="won",
                    stake_k=50.0, placed_at=now - timedelta(days=4),
                )
            )
        for i in range(8):
            rows.append(
                BetLedgerRecord(
                    bet_id=f"bet_lv_l_{i}", match_id="m2", mode="live", status="lost",
                    stake_k=50.0, placed_at=now - timedelta(days=5),
                )
            )
        for i in range(2):
            rows.append(
                BetLedgerRecord(
                    bet_id=f"bet_lv_v_{i}", match_id="m2", mode="live", status="void",
                    stake_k=50.0, placed_at=now - timedelta(days=6),
                )
            )
        for i in range(5):
            rows.append(
                BetLedgerRecord(
                    bet_id=f"bet_lv_p_{i}", match_id="m2", mode="live", status="pending",
                    stake_k=50.0, placed_at=now - timedelta(hours=3),
                )
            )
        # 10 older live bets (45 days ago): excluded at days=30, included at days=60
        for i in range(10):
            rows.append(
                BetLedgerRecord(
                    bet_id=f"bet_lv_old_{i}", match_id="m3", mode="live", status="won",
                    stake_k=50.0, placed_at=now - timedelta(days=45),
                )
            )
        session.add_all(rows)

    res_30 = await diag_client.get("/api/diagnostics/daily-review?days=30")
    assert res_30.status_code == 200
    bt30 = res_30.json()["bets_totals"]
    assert bt30["dry_run"] == {
        "total": 240,
        "settled": 190,
        "pending": 50,
        "won": 120,
        "lost": 60,
        "void": 10,
    }
    assert bt30["live"] == {
        "total": 35,
        "settled": 30,
        "pending": 5,
        "won": 20,
        "lost": 8,
        "void": 2,
    }
    assert bt30["all"] == {"total": 275, "settled": 220, "pending": 55}

    res_60 = await diag_client.get("/api/diagnostics/daily-review?days=60")
    assert res_60.status_code == 200
    bt60 = res_60.json()["bets_totals"]
    assert bt60["live"]["total"] == 45
    assert bt60["live"]["won"] == 30
    assert bt60["all"]["total"] == 285


@pytest.mark.asyncio
async def test_diagnostics_auth_protection_and_never_queries_app_settings(
    diag_client: AsyncClient,
) -> None:
    sentinel_proxy_pw = "SentinelAppSettingProxyPw777"
    sentinel_tg_tok = "777666:SentinelTelegramBotToken"

    async with get_session() as session:
        session.add(
            AppSettingRecord(
                key="runtime_config",
                value_json=json.dumps(
                    {
                        "proxy_url": f"http://u:{sentinel_proxy_pw}@192.0.2.55:8080",
                        "telegram_bot_token": sentinel_tg_tok,
                    }
                ),
            )
        )

    # Record every SQL statement executed during GET /api/diagnostics/daily-review
    executed_sql: list[str] = []
    sync_engine = get_engine().sync_engine

    def _capture_sql(_conn, _cursor, statement, _parameters, _context, _executemany):
        executed_sql.append(statement.lower())

    event.listen(sync_engine, "before_cursor_execute", _capture_sql)
    try:
        res_open = await diag_client.get("/api/diagnostics/daily-review")
        assert res_open.status_code == 200
        assert sentinel_proxy_pw not in res_open.text
        assert sentinel_tg_tok not in res_open.text
        assert executed_sql, "Expected SQL queries to execute"
        assert all("app_settings" not in sql for sql in executed_sql)
    finally:
        event.remove(sync_engine, "before_cursor_execute", _capture_sql)

    # Enable DashboardAuthMiddleware password protection
    store = get_config_store()
    store.settings.dashboard_password = "TestDiagPassword!2026"

    unauth = await diag_client.get("/api/diagnostics/daily-review")
    assert unauth.status_code == 401

    bad_tok = await diag_client.get(
        "/api/diagnostics/daily-review",
        headers={"Authorization": "Bearer v1.9999999999.invalidsig"},
    )
    assert bad_tok.status_code == 401

    login = await diag_client.post("/api/auth/login", json={"password": "TestDiagPassword!2026"})
    assert login.status_code == 200
    token = login.json()["token"]

    authed = await diag_client.get(
        "/api/diagnostics/daily-review",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert authed.status_code == 200
    assert authed.json()["window_days"] == 30
    assert sentinel_proxy_pw not in authed.text
    assert sentinel_tg_tok not in authed.text


@pytest.mark.asyncio
async def test_scheduler_next_run_at_refreshes_after_run_once_and_job_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "test_sched_next_run.sqlite3"
    store = get_config_store()
    old_db = store.settings.db_path
    old_sched = store.settings.scheduler_enabled
    old_interval = store.settings.scan_interval_minutes
    old_autobet = store.settings.auto_bet_enabled

    store.settings.db_path = db_file
    store.settings.scheduler_enabled = True
    store.settings.scan_interval_minutes = 5
    store.settings.auto_bet_enabled = False

    await close_db()
    await init_db(db_file)

    bus = get_event_bus()
    old_next_run = bus.state.next_run_at
    old_last_run = bus.state.last_run_at

    # Mock upstream providers so PreMatchPipeline.run_once makes zero network calls
    import backend.scheduler.pipeline as pipeline_mod

    monkeypatch.setattr(
        pipeline_mod,
        "fetch_raybet_prematch_matches",
        AsyncMock(return_value=([], ProviderHealth(status="healthy", latency_ms=1, message="mock"))),
    )
    monkeypatch.setattr(
        pipeline_mod,
        "check_all_providers_health",
        AsyncMock(return_value=({"balance_k": 100.0, "session_valid": True}, {})),
    )

    manager = SchedulerManager()
    try:
        manager.start()
        initial_next = bus.state.next_run_at
        assert initial_next is not None and initial_next.endswith("Z")

        # 1. Simulate stale next_run_at before a manual PreMatchPipeline.run_once call
        stale_ts = "2020-01-01T00:00:00Z"
        bus.state.next_run_at = stale_ts

        result = await manager.pipeline.run_once(trigger="manual")
        assert result["status"] == "completed"
        assert bus.state.last_run_at is not None
        assert bus.state.next_run_at is not None
        assert bus.state.next_run_at != stale_ts
        last_dt = datetime.fromisoformat(bus.state.last_run_at.replace("Z", "+00:00"))
        next_dt = datetime.fromisoformat(bus.state.next_run_at.replace("Z", "+00:00"))
        assert next_dt > last_dt

        # 2. Verify finally block still refreshes next_run_at even when run_once encounters an error
        async with get_session() as session:
            await session.execute(delete(PipelineRunRecord))
        bus.state.next_run_at = stale_ts
        monkeypatch.setattr(
            pipeline_mod,
            "fetch_raybet_prematch_matches",
            AsyncMock(side_effect=RuntimeError("simulated upstream failure")),
        )
        err_result = await manager.pipeline.run_once(trigger="manual")
        assert err_result["status"] == "error"
        assert bus.state.next_run_at is not None
        assert bus.state.next_run_at != stale_ts

        # 3. Simulate APScheduler EVENT_JOB_EXECUTED callback refreshing next_run_at
        bus.state.next_run_at = stale_ts
        unrelated_evt = JobExecutionEvent(
            code=EVENT_JOB_EXECUTED,
            job_id="other_job",
            jobstore="default",
            scheduled_run_time=datetime.now(timezone.utc),
        )
        manager._on_job_event(unrelated_evt)
        assert bus.state.next_run_at == stale_ts

        matching_evt = JobExecutionEvent(
            code=EVENT_JOB_EXECUTED,
            job_id=manager._job_id,
            jobstore="default",
            scheduled_run_time=datetime.now(timezone.utc),
        )
        manager._on_job_event(matching_evt)
        assert bus.state.next_run_at is not None
        assert bus.state.next_run_at != stale_ts
        assert bus.state.next_run_at.endswith("Z")

        # 3. Verify disabling scheduler clears next_run_at
        store.settings.scheduler_enabled = False
        assert manager.sync_next_run_at() is None
        assert bus.state.next_run_at is None

        # Re-enable and verify shutdown clears next_run_at
        store.settings.scheduler_enabled = True
        manager.reschedule()
        assert bus.state.next_run_at is not None
        manager.shutdown()
        assert bus.state.next_run_at is None
    finally:
        manager.shutdown()
        bus.state.next_run_at = old_next_run
        bus.state.last_run_at = old_last_run
        await close_db()
        store.settings.db_path = old_db
        store.settings.scheduler_enabled = old_sched
        store.settings.scan_interval_minutes = old_interval
        store.settings.auto_bet_enabled = old_autobet
