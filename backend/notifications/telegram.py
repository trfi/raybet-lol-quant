"""Async Telegram Bot alert client, Daily Digest, and authorized 2-way command poller."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import html
import time
from typing import Any

import httpx

from backend.config import get_config_store, mask_proxy_entry
from backend.proxy_pool import get_proxy_pool, is_proxy_error

TELEGRAM_API_BASE = "https://api.telegram.org"
SESSION_EXPIRY_COOLDOWN_SEC = 30 * 60
RISK_ALERT_COOLDOWN_SEC = 60 * 60
STEAM_ALERT_COOLDOWN_SEC = 30 * 60
_VN_TZ = timezone(timedelta(hours=7))
_MAX_TELEGRAM_TEXT_LEN = 3800


def _format_vn_start_time(raw: datetime | str | None) -> str:
    if raw is None:
        return "Chưa rõ giờ"
    dt: datetime | None
    if isinstance(raw, datetime):
        dt = raw
    else:
        text = str(raw).strip()
        if not text:
            return "Chưa rõ giờ"
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return text
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_VN_TZ).strftime("%H:%M %d/%m")


class TelegramNotifier:
    def __init__(self) -> None:
        self._last_sent: dict[str, float] = {}
        self._session_expired_alerted: bool = False

    def reset_session_expiry_cooldown(self) -> None:
        self._last_sent.pop("SESSION_EXPIRED", None)

    async def send_message(
        self, html_text: str, *, force: bool = False, chat_id_override: str | None = None
    ) -> tuple[bool, str]:
        store = get_config_store()
        cfg = store.settings
        if not force and not cfg.telegram_enabled:
            return False, "Telegram alerts disabled"
        token = (cfg.telegram_bot_token or "").strip()
        chat_id = (chat_id_override or cfg.telegram_chat_id or "").strip()
        if not token or not chat_id:
            return False, "Thiếu Telegram Bot Token hoặc Chat ID"

        url = f"{TELEGRAM_API_BASE}/bot{token}/sendMessage"
        payload = {
            "chat_id": chat_id,
            "text": html_text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        proxies: list[str | None] = store.effective_proxies() or [None]
        pool = get_proxy_pool()
        last_exc: Exception | None = None
        for current_proxy in proxies:
            try:
                async with httpx.AsyncClient(proxy=current_proxy, timeout=12.0) as client:
                    resp = await client.post(url, json=payload)
                if resp.status_code == 407:
                    raise httpx.ProxyError("HTTP 407 Proxy Authentication Required")
                if current_proxy:
                    pool.report_success(current_proxy)
                if resp.status_code == 200 and resp.json().get("ok"):
                    return True, "Đã gửi tin nhắn Telegram thành công"
                desc = resp.json().get("description", resp.text) if resp.text else f"HTTP {resp.status_code}"
                return False, f"Telegram từ chối ({resp.status_code}): {desc}"
            except Exception as exc:
                last_exc = exc
                if current_proxy and is_proxy_error(exc):
                    pool.report_failure(current_proxy, type(exc).__name__)
                    continue
                return False, f"Lỗi kết nối Telegram: {type(exc).__name__}"
        err_lbl = type(last_exc).__name__ if last_exc is not None else "ConnectionError"
        return False, f"Lỗi kết nối Telegram ({mask_proxy_entry(proxies[-1]) if proxies[-1] else 'direct'}): {err_lbl}"

    async def send_test_message(self) -> dict[str, Any]:
        cfg = get_config_store().settings
        mode_lbl = "LIVE (TIỀN THẬT)" if cfg.auto_bet_mode == "live" else "DRY-RUN (AN TOÀN)"
        text = (
            "🤖 <b>Raybet LOL Quant Desk — Kiểm tra kết nối</b>\n"
            f"• Auto-Bet: <b>{'BẬT' if cfg.auto_bet_enabled else 'TẮT'}</b> ({mode_lbl})\n"
            f"• Trần vốn ngày: <b>{cfg.daily_max_stake_k:g} K</b> | Stop-Loss: <b>-{cfg.daily_stop_loss_k:g} K</b>\n"
            "• Kết nối Telegram Bot 24/7 hoạt động bình thường."
        )
        ok, msg = await self.send_message(text, force=True)
        return {"ok": ok, "message": msg}

    async def notify_session_expired(self, reason: str) -> bool:
        cfg = get_config_store().settings
        if not (cfg.telegram_enabled and cfg.telegram_notify_on_expiry):
            return False
        now = time.monotonic()
        last = self._last_sent.get("SESSION_EXPIRED", 0.0)
        if now - last < SESSION_EXPIRY_COOLDOWN_SEC:
            return False
        self._last_sent["SESSION_EXPIRED"] = now
        self._session_expired_alerted = True
        safe_reason = html.escape(reason[:300])
        text = (
            "🚨 <b>[RAYBET] PHIÊN ĐĂNG NHẬP HẾT HẠN / CẦN CẬP NHẬT TOKEN</b>\n"
            f"• Chi tiết: <code>{safe_reason}</code>\n"
            "• Hành động: Mở Dashboard → Tab 4 → <b>Cập Nhật Nhanh Phiên Raybet</b> và dán <code>localStorage.json</code> mới."
        )
        ok, _ = await self.send_message(text)
        return ok

    async def notify_session_recovered(self, username: str, balance_k: float) -> bool:
        cfg = get_config_store().settings
        self.reset_session_expiry_cooldown()
        if not self._session_expired_alerted:
            return False
        self._session_expired_alerted = False
        if not (cfg.telegram_enabled and cfg.telegram_notify_on_expiry):
            return False
        text = (
            "✅ <b>[RAYBET] PHIÊN ĐĂNG NHẬP ĐÃ KHÔI PHỤC</b>\n"
            f"• Tài khoản: <b>{html.escape(username)}</b>\n"
            f"• Số dư hiện tại: <b>{balance_k:.2f} K</b>"
        )
        ok, _ = await self.send_message(text)
        return ok

    async def notify_bet_placed(
        self,
        *,
        mode: str,
        match_label: str,
        round_label: str,
        market_name_vi: str,
        selection_name_vi: str,
        odds: float,
        stake_k: float,
        win_prob: float,
        ev_pct: float,
        tier: str,
        today_staked_k: float,
        daily_max_stake_k: float,
        source: str = "AUTO-BET",
    ) -> bool:
        cfg = get_config_store().settings
        if not (cfg.telegram_enabled and cfg.telegram_notify_on_bet):
            return False
        badge = "💸 LIVE" if mode == "live" else "🧪 DRY-RUN"
        text = (
            f"🎯 <b>[{source} | {badge}] VÀO ĐƠN TIER {html.escape(tier)}</b>\n"
            f"• Trận: <b>{html.escape(match_label)}</b> ({html.escape(round_label)})\n"
            f"• Kèo: {html.escape(market_name_vi)} → <b>{html.escape(selection_name_vi)}</b>\n"
            f"• Odds: <b>{odds:.2f}</b> | Tiền cược: <b>{stake_k:g} K</b>\n"
            f"• Xác suất thắng: <b>{win_prob * 100:.1f}%</b> | EV: <b>{ev_pct:+.2f}%</b>\n"
            f"• Vốn đã dùng hôm nay: <b>{today_staked_k:g} / {daily_max_stake_k:g} K</b>"
        )
        ok, _ = await self.send_message(text)
        return ok

    async def notify_risk_limit_hit(self, key: str, title: str, details: str) -> bool:
        cfg = get_config_store().settings
        if not (cfg.telegram_enabled and cfg.telegram_notify_on_risk):
            return False
        now = time.monotonic()
        dedup_key = f"RISK:{key}"
        if now - self._last_sent.get(dedup_key, 0.0) < RISK_ALERT_COOLDOWN_SEC:
            return False
        self._last_sent[dedup_key] = now
        text = (
            f"🛑 <b>[KHÓA AN TOÀN VỐN] {html.escape(title)}</b>\n"
            f"• {html.escape(details)}\n"
            "• Auto-Bet đã tự động tạm dừng cho đến hết ngày (UTC+7)."
        )
        ok, _ = await self.send_message(text)
        return ok

    async def notify_bet_settled(
        self,
        *,
        mode: str,
        match_label: str,
        selection_name_vi: str,
        status: str,
        profit_k: float,
        today_pnl_k: float,
    ) -> bool:
        cfg = get_config_store().settings
        if not (cfg.telegram_enabled and cfg.telegram_notify_on_bet):
            return False
        icon = "✅ THẮNG" if status == "won" else ("❌ THUA" if status == "lost" else "⚪ HOÀN")
        badge = "LIVE" if mode == "live" else "DRY-RUN"
        text = (
            f"{icon} <b>[{badge}] TẤT TOÁN ĐƠN CƯỢC</b>\n"
            f"• Trận: <b>{html.escape(match_label)}</b> ({html.escape(selection_name_vi)})\n"
            f"• Lãi/Lỗ đơn: <b>{profit_k:+.2f} K</b> | Lãi/Lỗ hôm nay: <b>{today_pnl_k:+.2f} K</b>"
        )
        ok, _ = await self.send_message(text)
        return ok

    async def notify_steam_move(
        self,
        *,
        match_id: str,
        selection_id: str,
        match_label: str,
        round_label: str,
        market_name: str,
        selection_name: str,
        old_odds: float,
        new_odds: float,
        delta_prob_pct: float,
        direction: str,
        window_min: int = 30,
    ) -> bool:
        cfg = get_config_store().settings
        if not cfg.telegram_enabled:
            return False
        now = time.monotonic()
        dedup_key = f"STEAM:{match_id}:{selection_id}"
        if now - self._last_sent.get(dedup_key, 0.0) < STEAM_ALERT_COOLDOWN_SEC:
            return False
        self._last_sent[dedup_key] = now

        is_for = direction == "for"
        badge = "📈 TIỀN SHARP ĐỔ VÀO" if is_for else "⚠️ BIẾN ĐỘNG NGƯỢC CHIỀU"
        text = (
            f"⚡ <b>[STEAM MOVE] {badge}</b>\n"
            f"• Trận: <b>{html.escape(match_label)}</b> ({html.escape(round_label)})\n"
            f"• Kèo: {html.escape(market_name)} → <b>{html.escape(selection_name)}</b>\n"
            f"• Odds: <b>{old_odds:.2f} → {new_odds:.2f}</b> ({delta_prob_pct:+.2f}% xác suất trong {window_min}p)"
        )
        ok, _ = await self.send_message(text)
        return ok

    async def notify_match_steam_batch(
        self,
        *,
        match_id: str,
        match_label: str,
        items: list[Any],
    ) -> bool:
        cfg = get_config_store().settings
        if not cfg.telegram_enabled or not items:
            return False

        ordered = sorted(
            items,
            key=lambda it: (
                0 if getattr(it, "is_adverse_to_user", False) else 1,
                -abs(float(getattr(it.primary_alert, "delta_prob_pct", 0.0))),
            ),
        )
        has_adverse = any(getattr(it, "is_adverse_to_user", False) for it in ordered)
        badge = "⚠️ NGƯỢC CHIỀU ĐƠN/TÍN HIỆU" if has_adverse else "📊 BIẾN ĐỘNG ODDS"
        win_min = int(getattr(ordered[0], "window_min", 30))

        lines = [
            f"⚡ <b>[STEAM MOVE] {badge}</b>",
            f"• Trận: <b>{html.escape(match_label)}</b> (trong {win_min}p)",
        ]
        for it in ordered[:10]:
            p = it.primary_alert
            c = it.counter_alert
            rl = html.escape(str(it.round_label or "Toàn trận"))
            mkt = html.escape(str(it.market_name or ""))
            p_sel = html.escape(str(p.selection_name or ""))
            if c is not None:
                c_sel = html.escape(str(c.selection_name or ""))
                line = (
                    f"• [{rl}] {mkt}: <b>{p_sel}</b> {p.old_odds:.2f}→{p.new_odds:.2f} "
                    f"({p.delta_prob_pct:+.2f}%) | {c_sel} {c.old_odds:.2f}→{c.new_odds:.2f}"
                )
            else:
                line = (
                    f"• [{rl}] {mkt} → <b>{p_sel}</b>: "
                    f"{p.old_odds:.2f}→{p.new_odds:.2f} ({p.delta_prob_pct:+.2f}%)"
                )
            if getattr(it, "is_adverse_to_user", False):
                tag = html.escape(str(getattr(it, "user_context_tag", "") or "Đơn/Tín hiệu"))
                line += f" — ⚠️ <b>Ngược chiều ({tag})</b>"
            lines.append(line)

        if len(ordered) > 10:
            lines.append(f"• … và {len(ordered) - 10} kèo biến động khác")

        ok, _ = await self.send_message("\n".join(lines))
        return ok

    async def notify_new_matches(
        self,
        matches: list[dict[str, Any]],
        *,
        force: bool = False,
    ) -> tuple[bool, str]:
        cfg = get_config_store().settings
        if not matches:
            return False, "Không có trận mới để gửi"
        if not force and not (cfg.telegram_enabled and bool(getattr(cfg, "telegram_notify_new_matches", False))):
            return False, "Thông báo trận mới qua Telegram đang tắt"

        entry_blocks: list[str] = []
        for m in matches:
            home = html.escape(str(m.get("team_home") or "TBD"))
            away = html.escape(str(m.get("team_away") or "TBD"))
            bo = html.escape(str(m.get("bo_format") or "BO3"))
            tour = html.escape(str(m.get("tournament_name") or "Giải đấu LOL"))
            time_vn = html.escape(_format_vn_start_time(m.get("start_time")))
            home_odds = m.get("home_odds")
            away_odds = m.get("away_odds")
            odds_part = ""
            if (
                isinstance(home_odds, (int, float))
                and isinstance(away_odds, (int, float))
                and home_odds > 1.0
                and away_odds > 1.0
            ):
                odds_part = f" · Odds: <b>{home_odds:.2f} / {away_odds:.2f}</b>"
            entry_blocks.append(
                f"• <b>{home} vs {away}</b> ({bo})\n"
                f"  Giải: {tour} · Giờ: <b>{time_vn}</b> (UTC+7){odds_part}"
            )

        total = len(entry_blocks)
        chunks: list[list[str]] = []
        current: list[str] = []
        current_len = 0
        header_budget = 96
        for block in entry_blocks:
            add_len = len(block) + 1
            if current and current_len + add_len + header_budget > _MAX_TELEGRAM_TEXT_LEN:
                chunks.append(current)
                current = [block]
                current_len = len(block)
            else:
                current.append(block)
                current_len += add_len
        if current:
            chunks.append(current)

        chunk_count = len(chunks)
        last_msg = "Đã gửi thông báo trận mới qua Telegram"
        for idx, chunk in enumerate(chunks, start=1):
            suffix = f" ({idx}/{chunk_count})" if chunk_count > 1 else ""
            header = f"🆕 <b>[TRẬN LOL MỚI] Phát hiện {total} trận đấu mới{suffix}</b>"
            text = "\n".join([header, *chunk])
            ok, msg = await self.send_message(text, force=force)
            last_msg = msg
            if not ok:
                return False, msg
        return True, last_msg

    async def send_daily_digest(self, summary: dict[str, Any]) -> bool:
        cfg = get_config_store().settings
        if not (cfg.telegram_enabled and bool(getattr(cfg, "telegram_daily_digest_enabled", True))):
            return False

        date_vn = str(summary.get("date_vn") or "")
        mode = str(summary.get("mode") or cfg.auto_bet_mode or "dry_run").upper()
        bets_count = int(summary.get("bets_count") or 0)
        won = int(summary.get("won_bets") or 0)
        lost = int(summary.get("lost_bets") or 0)
        pending = int(summary.get("pending_bets") or 0)
        hit_rate = float(summary.get("hit_rate") or 0.0) * 100.0
        staked_k = float(summary.get("staked_k") or 0.0)
        pnl_k = float(summary.get("pnl_k") or 0.0)
        avg_clv = summary.get("avg_clv_pct")
        clv_str = f"{float(avg_clv):+.2f}%" if avg_clv is not None else "N/A"
        ai_cost = float(summary.get("ai_cost_usd") or 0.0)
        session_ok = bool(summary.get("session_valid", False))
        balance_k = float(summary.get("balance_k") or 0.0)

        text = (
            f"📊 <b>[TỔNG KẾT NGÀY {html.escape(date_vn)} | UTC+7]</b>\n"
            f"• Chế độ: <b>{html.escape(mode)}</b> | Số dư Raybet: <b>{balance_k:.1f} K</b>\n"
            f"• Đơn hôm nay: <b>{bets_count}</b> (Thắng {won} / Thua {lost} / Chờ {pending})\n"
            f"• Tỉ lệ thắng: <b>{hit_rate:.1f}%</b> | Vốn vào: <b>{staked_k:g} K</b>\n"
            f"• Lãi/Lỗ thực tế: <b>{pnl_k:+.2f} K</b> | CLV TB: <b>{clv_str}</b>\n"
            f"• Chi phí AI (24h): <b>${ai_cost:.4f}</b>\n"
            f"• Phiên Raybet: <b>{'✅ Ổn định' if session_ok else '🚨 Cần cập nhật token'}</b>"
        )
        ok, _ = await self.send_message(text)
        return ok


class TelegramCommandPoller:
    """Authorized 2-way Telegram Bot command poller (/status, /pnl, /bets, /pause, /resume)."""

    def __init__(self, notifier: TelegramNotifier | None = None) -> None:
        self._notifier = notifier or get_telegram_notifier()
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._offset: int = 0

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
        cmd = raw_text.split()[0].split("@")[0].lower()

        if cmd == "/status":
            return await self._cmd_status()
        if cmd == "/pnl":
            return await self._cmd_pnl()
        if cmd == "/bets":
            return await self._cmd_bets()
        if cmd == "/pause":
            return await self._cmd_set_autobet(False)
        if cmd == "/resume":
            return await self._cmd_set_autobet(True)
        return None

    async def _cmd_status(self) -> str:
        from backend.autobet.locks import compute_daily_risk_state
        from backend.db.engine import get_session
        from backend.db.repository import list_matches, list_predictions
        from backend.scheduler.events import get_event_bus

        cfg = get_config_store().settings
        state = get_event_bus().state
        async with get_session() as session:
            risk = await compute_daily_risk_state(session, mode=cfg.auto_bet_mode)
            matches = await list_matches(session, status="pre_match")
            preds = await list_predictions(session, min_win_prob=0.0, min_ev_pct=-100.0, include_skip=False, limit=200)

        bal = state.account_balance_k if state.account_balance_k is not None else cfg.bankroll_k
        sess_lbl = "✅ Hợp lệ" if state.account_session_valid else ("⚠️ Chưa rõ" if state.account_session_valid is None else "🚨 Hết hạn")
        return (
            "📡 <b>[TRẠNG THÁI HỆ THỐNG]</b>\n"
            f"• Auto-Bet: <b>{'BẬT' if cfg.auto_bet_enabled else 'TẮT'}</b> ({risk.mode.upper()})\n"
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


_notifier: TelegramNotifier | None = None
_command_poller: TelegramCommandPoller | None = None


def get_telegram_notifier() -> TelegramNotifier:
    global _notifier
    if _notifier is None:
        _notifier = TelegramNotifier()
    return _notifier


def get_telegram_command_poller() -> TelegramCommandPoller:
    global _command_poller
    if _command_poller is None:
        _command_poller = TelegramCommandPoller(get_telegram_notifier())
    return _command_poller
