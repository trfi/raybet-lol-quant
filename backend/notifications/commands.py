"""Authorized 2-way Telegram Bot command poller, slash-menu registration, and command handlers."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import html
import re
from typing import Any

import httpx

from backend.config import get_config_store
from backend.notifications.telegram import (
    TELEGRAM_API_BASE,
    TelegramNotifier,
    _format_vn_start_time,
    get_telegram_notifier,
)
from backend.proxy_pool import get_proxy_pool, is_proxy_error

MAX_AUTOSCAN_RESUME_HOURS = 168.0
_DURATION_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*([hm])$", re.I)

TELEGRAM_BOT_COMMANDS: list[dict[str, str]] = [
    {"command": "status", "description": "Trạng thái hệ thống, Auto-Bet, Auto-Scan & bộ quét mới"},
    {"command": "signals", "description": "Top tín hiệu Tier S / A đang hoạt động"},
    {"command": "matches", "description": "Lịch các trận LOL sắp đấu (UTC+7)"},
    {"command": "bets", "description": "Danh sách đơn cược đang chờ kết quả"},
    {"command": "pnl", "description": "Báo cáo lãi/lỗ hôm nay, tích lũy, CLV & chi phí AI"},
    {"command": "checknew", "description": "Quét nhanh trận LOL mới trên Raybet (nhẹ, không tốn AI)"},
    {"command": "watch", "description": "Xem hoặc bật/tắt bộ quét trận mới (/watch on|off)"},
    {"command": "scan", "description": "Chạy ngay 1 lượt quét & phân tích đầy đủ"},
    {"command": "autoscan", "description": "Bật/tắt hoặc hẹn giờ Auto-Scan (/autoscan on|off|3h)"},
    {"command": "health", "description": "Tình trạng 4 nguồn dữ liệu & proxy pool"},
    {"command": "pause", "description": "Tạm dừng Auto-Bet"},
    {"command": "resume", "description": "Bật lại Auto-Bet"},
    {"command": "help", "description": "Danh sách toàn bộ lệnh & hướng dẫn cú pháp"},
]


def _parse_resume_duration(token: str) -> timedelta | None:
    m = _DURATION_RE.match((token or "").strip())
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2).lower()
    if val <= 0:
        return None
    hours = val if unit == "h" else val / 60.0
    if hours < (1.0 / 60.0) or hours > MAX_AUTOSCAN_RESUME_HOURS:
        return None
    return timedelta(hours=hours)


class TelegramCommandPoller:
    """Authorized 2-way Telegram Bot command poller with automatic slash-menu registration."""

    def __init__(self, notifier: TelegramNotifier | None = None) -> None:
        self._notifier = notifier or get_telegram_notifier()
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._offset: int = 0
        self._synced_menu_token: str = ""

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> bool:
        if self.is_running:
            return True
        cfg = get_config_store().settings
        if not (
            cfg.telegram_enabled
            and bool(getattr(cfg, "telegram_commands_enabled", False))
            and (cfg.telegram_bot_token or "").strip()
            and (cfg.telegram_chat_id or "").strip()
        ):
            return False
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(self._poll_loop(), name="telegram-command-poller")
        return True

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    async def sync_bot_commands(self, token: str | None = None) -> bool:
        """Register the Telegram '/' autocomplete command menu via setMyCommands."""
        store = get_config_store()
        tok = (token if token is not None else (store.settings.telegram_bot_token or "")).strip()
        if not tok:
            return False
        pool = get_proxy_pool()
        proxies: list[str | None] = store.effective_proxies() or [None]
        url = f"{TELEGRAM_API_BASE}/bot{tok}/setMyCommands"
        payload = {"commands": TELEGRAM_BOT_COMMANDS}
        for current_proxy in proxies:
            try:
                async with httpx.AsyncClient(proxy=current_proxy, timeout=12.0) as client:
                    resp = await client.post(url, json=payload)
                if resp.status_code == 407:
                    raise httpx.ProxyError("HTTP 407 Proxy Authentication Required")
                if current_proxy:
                    pool.report_success(current_proxy)
                if resp.status_code == 200 and resp.json().get("ok"):
                    self._synced_menu_token = tok
                    return True
                return False
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if current_proxy and is_proxy_error(exc):
                    pool.report_failure(current_proxy, type(exc).__name__)
                    continue
                return False
        return False

    async def _get_updates(self, token: str, params: dict[str, Any]) -> list[dict[str, Any]] | None:
        store = get_config_store()
        pool = get_proxy_pool()
        proxies: list[str | None] = store.effective_proxies() or [None]
        url = f"{TELEGRAM_API_BASE}/bot{token}/getUpdates"
        for current_proxy in proxies:
            try:
                async with httpx.AsyncClient(proxy=current_proxy, timeout=30.0) as client:
                    resp = await client.get(url, params=params)
                if resp.status_code == 407:
                    raise httpx.ProxyError("HTTP 407 Proxy Authentication Required")
                if current_proxy:
                    pool.report_success(current_proxy)
                if resp.status_code == 200:
                    data = resp.json()
                    return list(data.get("result") or [])
                return None
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if current_proxy and is_proxy_error(exc):
                    pool.report_failure(current_proxy, type(exc).__name__)
                    continue
                return None
        return None

    async def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            store = get_config_store()
            cfg = store.settings
            token = (cfg.telegram_bot_token or "").strip()
            chat_id = (cfg.telegram_chat_id or "").strip()
            if not (cfg.telegram_enabled and bool(getattr(cfg, "telegram_commands_enabled", False)) and token and chat_id):
                await self._sleep_cancelable(10.0)
                continue

            if token != self._synced_menu_token:
                await self.sync_bot_commands(token)

            params: dict[str, Any] = {"timeout": 20, "allowed_updates": ["message"]}
            if self._offset > 0:
                params["offset"] = self._offset

            try:
                updates = await self._get_updates(token, params)
                if updates is not None:
                    for upd in updates:
                        uid = int(upd.get("update_id") or 0)
                        if uid >= self._offset:
                            self._offset = uid + 1
                        reply = await self.handle_command_update(upd)
                        if reply:
                            await self._notifier.send_message(reply, force=True, chat_id_override=chat_id)
                else:
                    await self._sleep_cancelable(5.0)
            except asyncio.CancelledError:
                raise
            except Exception:
                await self._sleep_cancelable(5.0)

    async def _sleep_cancelable(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    async def handle_command_update(self, update: dict[str, Any]) -> str | None:
        """Validate sender chat_id strictly against configured telegram_chat_id and execute command."""
        cfg = get_config_store().settings
        allowed_chat = (cfg.telegram_chat_id or "").strip()
        if not allowed_chat:
            return None

        msg = update.get("message")
        if not isinstance(msg, dict):
            return None
        chat = msg.get("chat") if isinstance(msg.get("chat"), dict) else {}
        sender_chat_id = str(chat.get("id") if chat.get("id") is not None else "").strip()
        if not sender_chat_id or sender_chat_id != allowed_chat:
            return None

        raw_text = str(msg.get("text") or "").strip()
        if not raw_text.startswith("/"):
            return None
        parts = raw_text.split()
        cmd = parts[0].split("@")[0].lower()
        args = parts[1:]

        if cmd in {"/help", "/start"}:
            return self._cmd_help()
        if cmd == "/status":
            return await self._cmd_status()
        if cmd == "/pnl":
            return await self._cmd_pnl()
        if cmd == "/bets":
            return await self._cmd_bets()
        if cmd == "/signals":
            return await self._cmd_signals(args)
        if cmd == "/matches":
            return await self._cmd_matches()
        if cmd == "/checknew":
            return await self._cmd_checknew()
        if cmd == "/watch":
            return await self._cmd_watch(args)
        if cmd == "/scan":
            return await self._cmd_scan()
        if cmd == "/autoscan":
            return await self._cmd_autoscan(args)
        if cmd == "/health":
            return self._cmd_health()
        if cmd == "/pause":
            return await self._cmd_set_autobet(False)
        if cmd == "/resume":
            return await self._cmd_set_autobet(True)
        return None

    def _cmd_help(self) -> str:
        return (
            "🤖 <b>[DANH SÁCH LỆNH TELEGRAM]</b>\n"
            "<b>Theo dõi</b>\n"
            "• /status — Tổng quan hệ thống, Auto-Bet, Auto-Scan &amp; bộ quét mới\n"
            "• /signals [S|A|B|all] — Top tín hiệu đang hoạt động (mặc định S, A)\n"
            "• /matches — Lịch trận LOL sắp đấu (UTC+7)\n"
            "• /bets — Đơn cược đang chờ kết quả\n"
            "• /pnl — Lãi/lỗ hôm nay, tích lũy, CLV &amp; chi phí AI\n"
            "• /health — Trạng thái 4 nguồn dữ liệu &amp; proxy pool\n"
            "<b>Bộ quét trận LOL mới (độc lập)</b>\n"
            "• /checknew — Quét nhẹ trận mới ngay lập tức\n"
            "• /watch [on|off] — Xem hoặc bật/tắt bộ quét trận mới\n"
            "<b>Điều khiển vận hành</b>\n"
            "• /scan — Kích hoạt 1 lượt quét &amp; phân tích đầy đủ\n"
            "• /autoscan [on|off|3h|30m] — Bật/tắt hoặc hẹn giờ Auto-Scan\n"
            "• /pause / /resume — Tạm dừng hoặc bật lại Auto-Bet"
        )

    async def _cmd_status(self) -> str:
        from backend.autobet.locks import compute_daily_risk_state
        from backend.db.engine import get_session
        from backend.db.repository import list_matches, list_predictions
        from backend.scheduler.events import get_event_bus
        from backend.scheduler.new_match_watcher import get_new_match_watcher

        cfg = get_config_store().settings
        state = get_event_bus().state
        async with get_session() as session:
            risk = await compute_daily_risk_state(session, mode=cfg.auto_bet_mode)
            matches = await list_matches(session, status="pre_match")
            preds = await list_predictions(session, min_win_prob=0.0, min_ev_pct=-100.0, include_skip=False, limit=200)
        watcher = await get_new_match_watcher().get_status()

        bal = state.account_balance_k if state.account_balance_k is not None else cfg.bankroll_k
        sess_lbl = "✅ Hợp lệ" if state.account_session_valid else ("⚠️ Chưa rõ" if state.account_session_valid is None else "🚨 Hết hạn")

        if cfg.scheduler_enabled:
            nxt_scan = f", kế tiếp {_format_vn_start_time(state.next_run_at)}" if state.next_run_at else ""
            autoscan_lbl = f"BẬT ({cfg.scan_interval_minutes}p{nxt_scan})"
        elif cfg.scheduler_resume_at:
            autoscan_lbl = f"TẠM DỪNG (hẹn bật {_format_vn_start_time(cfg.scheduler_resume_at)})"
        else:
            autoscan_lbl = "TẠM DỪNG"

        if watcher["enabled"]:
            watch_lbl = f"BẬT ({watcher['interval_minutes']}p, nhớ {watcher['known_matches_count']} trận)"
        else:
            watch_lbl = f"TẮT (nhớ {watcher['known_matches_count']} trận)"

        return (
            "📡 <b>[TRẠNG THÁI HỆ THỐNG]</b>\n"
            f"• Auto-Bet: <b>{'BẬT' if cfg.auto_bet_enabled else 'TẮT'}</b> ({risk.mode.upper()})\n"
            f"• Auto-Scan: <b>{html.escape(autoscan_lbl)}</b>\n"
            f"• Quét trận mới: <b>{html.escape(watch_lbl)}</b>\n"
            f"• Phiên Raybet: <b>{sess_lbl}</b> | Số dư: <b>{bal:.1f} K</b>\n"
            f"• Trận sắp đấu: <b>{len(matches)}</b> | Tín hiệu hoạt động: <b>{len(preds)}</b>\n"
            f"• Vốn hôm nay: <b>{risk.today_staked_k:g} / {risk.daily_max_stake_k:g} K</b> | Lãi/Lỗ: <b>{risk.today_realized_pnl_k:+.1f} K</b>"
        )

    async def _cmd_pnl(self) -> str:
        from backend.app.services.usage_service import get_ai_usage_summary
        from backend.autobet.locks import compute_daily_risk_state
        from backend.db.engine import get_session
        from backend.db.repository import list_bets

        cfg = get_config_store().settings
        mode = (cfg.auto_bet_mode or "dry_run").strip().lower()
        async with get_session() as session:
            risk = await compute_daily_risk_state(session, mode=mode)
            rows = await list_bets(session, mode=mode, status="all", limit=500)
            usage = await get_ai_usage_summary(session)

        active = [r for r in rows if r.status != "cancelled"]
        won = sum(1 for r in active if r.status == "won")
        lost = sum(1 for r in active if r.status == "lost")
        decided = won + lost
        hit_rate = (won / decided * 100.0) if decided > 0 else 0.0
        total_pnl = sum(float(r.profit_k or 0.0) for r in active)
        clvs = [float(r.clv_pct) for r in active if getattr(r, "clv_pct", None) is not None]
        clv_str = f"{sum(clvs) / len(clvs):+.2f}% ({len(clvs)} mẫu)" if clvs else "N/A"
        return (
            f"💰 <b>[BÁO CÁO P&amp;L — {mode.upper()}]</b>\n"
            f"• Hôm nay ({risk.today_date_vn}): <b>{risk.today_realized_pnl_k:+.2f} K</b> ({risk.today_auto_bets_count} đơn)\n"
            f"• Tổng tích lũy: <b>{total_pnl:+.2f} K</b> | Winrate: <b>{hit_rate:.1f}%</b> ({won}W-{lost}L)\n"
            f"• CLV trung bình: <b>{clv_str}</b>\n"
            f"• Chi phí AI (24h): <b>${float(usage.get('last_24h_cost_usd') or 0.0):.4f}</b>"
        )

    async def _cmd_bets(self) -> str:
        from backend.db.engine import get_session
        from backend.db.repository import list_bets

        async with get_session() as session:
            pending = await list_bets(session, mode="all", status="pending", limit=10)

        if not pending:
            return "📋 <b>[ĐƠN ĐANG CHỜ]</b>\n• Hiện không có đơn cược nào đang chờ kết quả."
        lines = [f"📋 <b>[ĐƠN ĐANG CHỜ ({len(pending)})]</b>"]
        for b in pending[:10]:
            badge = "LIVE" if b.mode == "live" else "DRY"
            lines.append(
                f"• [{badge}] <b>{html.escape(b.match_label)}</b> — {html.escape(b.selection_name_vi)} "
                f"@ <b>{b.executed_odds:.2f}</b> ({b.stake_k:g} K)"
            )
        return "\n".join(lines)

    async def _cmd_signals(self, args: list[str]) -> str:
        from backend.db.engine import get_session
        from backend.db.repository import list_predictions

        raw_arg = args[0].strip().upper() if args else ""
        if raw_arg == "ALL":
            tiers = ["S", "A", "B"]
            title_tiers = "S/A/B"
        elif raw_arg in {"S", "A", "B"}:
            tiers = [raw_arg]
            title_tiers = raw_arg
        else:
            tiers = ["S", "A"]
            title_tiers = "S/A"

        async with get_session() as session:
            items = await list_predictions(session, tiers=tiers, include_skip=False, limit=10)
            fallback_b_count = 0
            if not items and tiers == ["S", "A"]:
                b_items = await list_predictions(session, tiers=["B"], include_skip=False, limit=100)
                fallback_b_count = len(b_items)

        if not items:
            extra = f" (có {fallback_b_count} tín hiệu Tier B — gõ /signals B để xem)" if fallback_b_count > 0 else ""
            return f"🎯 <b>[TÍN HIỆU TIER {title_tiers}]</b>\n• Hiện chưa có tín hiệu nào phù hợp{extra}."

        lines = [f"🎯 <b>[TOP TÍN HIỆU TIER {title_tiers} ({len(items)})]</b>"]
        for p in items[:10]:
            match_lbl = html.escape(f"{p.team_a} vs {p.team_b}".strip())
            rl = html.escape(p.round_label or "Toàn trận")
            mkt = html.escape(p.market_name_vi or p.market_type)
            sel = html.escape(p.selection_name_vi or "")
            lines.append(
                f"• [<b>{html.escape(p.tier)}</b>] <b>{match_lbl}</b> ({rl})\n"
                f"  {mkt} → <b>{sel}</b> @ <b>{p.decimal_odds:.2f}</b> | "
                f"Win <b>{p.win_prob * 100:.1f}%</b> | EV <b>{p.ev_pct:+.1f}%</b> | Kelly <b>{p.kelly_stake_k:g} K</b>"
            )
        return "\n".join(lines)

    async def _cmd_matches(self) -> str:
        from backend.db.engine import get_session
        from backend.db.repository import list_matches, list_predictions

        async with get_session() as session:
            matches = await list_matches(session, status="pre_match")
            preds = await list_predictions(session, include_skip=False, limit=500)

        if not matches:
            return "🗓️ <b>[TRẬN LOL SẮP ĐẤU]</b>\n• Chưa có trận sắp đấu nào trong cơ sở dữ liệu (gõ /scan hoặc /checknew)."

        sig_counts: dict[str, int] = {}
        for p in preds:
            sig_counts[p.match_id] = sig_counts.get(p.match_id, 0) + 1

        lines = [f"🗓️ <b>[TRẬN LOL SẮP ĐẤU ({len(matches)})]</b>"]
        for m in matches[:15]:
            bo_lbl = "OUTRIGHT" if m.bo_type == 0 else f"BO{m.bo_type}"
            time_vn = html.escape(_format_vn_start_time(m.start_time))
            tour = html.escape(m.tournament_name or "LOL")
            teams = html.escape(f"{m.team_home} vs {m.team_away}".strip())
            sc = sig_counts.get(m.match_id, 0)
            sig_part = f" · <b>{sc} tín hiệu</b>" if sc > 0 else ""
            lines.append(f"• <b>{teams}</b> ({bo_lbl})\n  {tour} · <b>{time_vn}</b> (UTC+7){sig_part}")
        if len(matches) > 15:
            lines.append(f"• … và {len(matches) - 15} trận khác")
        return "\n".join(lines)

    async def _cmd_checknew(self) -> str:
        from backend.scheduler.new_match_watcher import get_new_match_watcher

        res = await get_new_match_watcher().check_once(trigger="manual")
        msg = html.escape(str(res.get("message") or ""))
        filtered = int(res.get("filtered_showmatch_count") or 0)
        extra = f"\n• Đã lọc bỏ {filtered} trận showmatch/amateur." if filtered > 0 else ""
        if res.get("notified"):
            return f"✅ <b>[QUÉT TRẬN MỚI]</b> {msg}{extra}"
        if res.get("ok"):
            return f"🔎 <b>[QUÉT TRẬN MỚI]</b> {msg}{extra}"
        return f"⚠️ <b>[QUÉT TRẬN MỚI]</b> {msg}{extra}"

    async def _cmd_watch(self, args: list[str]) -> str:
        from backend.db.engine import get_session
        from backend.db.repository import save_runtime_settings
        from backend.scheduler.new_match_watcher import get_new_match_watcher
        from backend.scheduler.pipeline import get_scheduler_manager

        watcher = get_new_match_watcher()
        if not args:
            st = await watcher.get_status()
            state_lbl = "BẬT" if st["enabled"] else ("CHỜ BẬT TELEGRAM" if st["watcher_enabled"] else "TẮT")
            last_chk = _format_vn_start_time(st["last_checked_at"]) if st["last_checked_at"] else "Chưa quét"
            next_chk = _format_vn_start_time(st["next_run_at"]) if st["enabled"] and st["next_run_at"] else "—"
            lines = [
                "👀 <b>[BỘ QUÉT TRẬN LOL MỚI]</b>",
                f"• Trạng thái: <b>{state_lbl}</b> | Chu kỳ: <b>{st['interval_minutes']} phút</b>",
                f"• Đã ghi nhớ: <b>{st['known_matches_count']}</b> trận",
                f"• Quét gần nhất: <b>{html.escape(last_chk)}</b> | Kế tiếp: <b>{html.escape(next_chk)}</b>",
            ]
            if st["last_message"]:
                lines.append(f"• Kết quả gần nhất: {html.escape(st['last_message'])}")
            lines.append("• Điều khiển: <code>/watch on</code> | <code>/watch off</code> | <code>/checknew</code>")
            return "\n".join(lines)

        action = args[0].strip().lower()
        if action not in {"on", "off"}:
            return "ℹ️ Cú pháp: <code>/watch</code> (xem trạng thái), <code>/watch on</code> hoặc <code>/watch off</code>."

        enable = action == "on"
        store = get_config_store()
        store.settings.telegram_notify_new_matches = enable
        async with get_session() as session:
            await save_runtime_settings(session, store.persist_dict())
        get_scheduler_manager().reschedule()
        st = await watcher.get_status()
        if enable:
            nxt = f" Lần quét kế tiếp: <b>{html.escape(_format_vn_start_time(st['next_run_at']))}</b>." if st["next_run_at"] else ""
            return f"▶️ <b>[BỘ QUÉT TRẬN MỚI]</b> Đã <b>BẬT</b> (mỗi {st['interval_minutes']} phút, độc lập với Auto-Scan).{nxt}"
        return "⏸️ <b>[BỘ QUÉT TRẬN MỚI]</b> Đã <b>TẮT</b> quét trận mới định kỳ."

    async def _cmd_scan(self) -> str:
        from backend.scheduler.pipeline import get_scheduler_manager

        res = get_scheduler_manager().trigger_background(
            force_refresh_stats=False,
            include_props=True,
            trigger="telegram",
        )
        if res.get("status") == "already_running":
            return "⏳ <b>[QUÉT PHÂN TÍCH]</b> Hệ thống đang chạy lượt quét trước đó, vui lòng chờ hoàn tất."
        return "🚀 <b>[QUÉT PHÂN TÍCH]</b> Đã kích hoạt 1 lượt quét &amp; phân tích kèo LOL đầy đủ. Gõ /status hoặc /signals sau ít phút để xem kết quả."

    async def _cmd_autoscan(self, args: list[str]) -> str:
        from backend.db.engine import get_session
        from backend.db.repository import save_runtime_settings
        from backend.scheduler.events import get_event_bus
        from backend.scheduler.pipeline import get_scheduler_manager

        store = get_config_store()
        cfg = store.settings
        state = get_event_bus().state

        if not args:
            if cfg.scheduler_enabled:
                nxt = f" | Kế tiếp: <b>{html.escape(_format_vn_start_time(state.next_run_at))}</b>" if state.next_run_at else ""
                status_line = f"• Trạng thái: <b>BẬT</b> (mỗi {cfg.scan_interval_minutes} phút){nxt}"
            elif cfg.scheduler_resume_at:
                status_line = (
                    f"• Trạng thái: <b>TẠM DỪNG</b> — Tự bật lại lúc "
                    f"<b>{html.escape(_format_vn_start_time(cfg.scheduler_resume_at))}</b> (UTC+7)"
                )
            else:
                status_line = "• Trạng thái: <b>TẠM DỪNG</b> (chưa hẹn giờ tự bật lại)"
            return (
                "🔄 <b>[AUTO-SCAN CHÍNH]</b>\n"
                f"{status_line}\n"
                "• Điều khiển: <code>/autoscan on</code> | <code>/autoscan off</code> | <code>/autoscan 3h</code> | <code>/autoscan 30m</code>"
            )

        token = args[0].strip().lower()
        if token == "on":
            cfg.scheduler_enabled = True
            cfg.scheduler_resume_at = ""
            async with get_session() as session:
                await save_runtime_settings(session, store.persist_dict())
            get_scheduler_manager().reschedule()
            nxt = state.next_run_at
            nxt_part = f" Lần quét kế tiếp: <b>{html.escape(_format_vn_start_time(nxt))}</b>." if nxt else ""
            return f"▶️ <b>[AUTO-SCAN]</b> Đã <b>BẬT</b> quét định kỳ (mỗi {cfg.scan_interval_minutes} phút).{nxt_part}"

        if token == "off":
            cfg.scheduler_enabled = False
            cfg.scheduler_resume_at = ""
            async with get_session() as session:
                await save_runtime_settings(session, store.persist_dict())
            get_scheduler_manager().reschedule()
            return "⏸️ <b>[AUTO-SCAN]</b> Đã <b>TẠM DỪNG</b> quét định kỳ (bộ quét trận mới nếu đang bật vẫn chạy độc lập)."

        delta = _parse_resume_duration(token)
        if delta is not None:
            target_utc = (datetime.now(timezone.utc) + delta).replace(microsecond=0)
            target_iso = target_utc.isoformat().replace("+00:00", "Z")
            cfg.scheduler_enabled = False
            cfg.scheduler_resume_at = target_iso
            async with get_session() as session:
                await save_runtime_settings(session, store.persist_dict())
            get_scheduler_manager().reschedule()
            return (
                "⏰ <b>[AUTO-SCAN]</b> Đã tạm dừng và hẹn tự bật lại lúc "
                f"<b>{html.escape(_format_vn_start_time(target_utc))}</b> (UTC+7)."
            )

        return (
            "ℹ️ Cú pháp không hợp lệ. Dùng: <code>/autoscan on</code>, <code>/autoscan off</code>, "
            "hoặc hẹn giờ dạng <code>/autoscan 3h</code> / <code>/autoscan 45m</code> (tối đa 168h)."
        )

    def _cmd_health(self) -> str:
        from backend.scheduler.events import get_event_bus

        store = get_config_store()
        cfg = store.settings
        providers = get_event_bus().state.providers
        icon_map = {"healthy": "✅", "degraded": "⚠️", "offline": "❌", "unconfigured": "⚪"}
        label_map = [("raybet", "Raybet"), ("lol_stats", "LoL Stats"), ("jev", "Gemini Decision 2"), ("llm", "LLM")]

        lines = ["🩺 <b>[SỨC KHỎE NGUỒN DỮ LIỆU &amp; PROXY]</b>"]
        for key, label in label_map:
            h = providers.get(key)
            if h is None:
                lines.append(f"• ⚪ <b>{label}</b>: chưa kiểm tra")
                continue
            icon = icon_map.get(h.status, "⚪")
            lat = f" ({h.latency_ms}ms)" if h.latency_ms else ""
            msg = html.escape((h.message or h.status)[:120])
            lines.append(f"• {icon} <b>{label}</b>{lat}: {msg}")

        pool = get_proxy_pool()
        pool.sync_proxies(store.all_configured_proxies())
        entries = pool.status_payload()
        if not cfg.proxy_enabled:
            lines.append("• Proxy: <b>TẮT</b> (kết nối trực tiếp)")
        elif not entries:
            lines.append("• Proxy: <b>BẬT</b> nhưng chưa có proxy nào trong danh sách")
        else:
            healthy_cnt = sum(1 for e in entries if e.get("healthy"))
            active = next((e for e in entries if e.get("is_active")), entries[0])
            active_lbl = html.escape(str(active.get("proxy") or ""))
            lines.append(f"• Proxy: <b>{healthy_cnt}/{len(entries)}</b> khả dụng · Đang dùng: <code>{active_lbl}</code>")
        return "\n".join(lines)

    async def _cmd_set_autobet(self, enabled: bool) -> str:
        from backend.db.engine import get_session
        from backend.db.repository import save_runtime_settings

        store = get_config_store()
        store.settings.auto_bet_enabled = enabled
        async with get_session() as session:
            await save_runtime_settings(session, store.persist_dict())
        if enabled:
            return "▶️ <b>[AUTO-BET]</b> Đã <b>BẬT LẠI</b> Auto-Bet và lưu cấu hình."
        return "⏸️ <b>[AUTO-BET]</b> Đã <b>TẠM DỪNG</b> Auto-Bet và lưu cấu hình."


_command_poller: TelegramCommandPoller | None = None


def get_telegram_command_poller() -> TelegramCommandPoller:
    global _command_poller
    if _command_poller is None:
        _command_poller = TelegramCommandPoller(get_telegram_notifier())
    return _command_poller
