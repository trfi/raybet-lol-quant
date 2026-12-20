"""Async Telegram Bot alert client and Daily Digest (2-way poller lives in commands.py)."""
from __future__ import annotations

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
        all_opening = all(getattr(it.primary_alert, "basis", "window_30m") == "opening" for it in ordered)
        win_min = int(getattr(ordered[0], "window_min", 30))
        span_label = f"so với giá mở cửa, ~{win_min}p" if all_opening else f"trong {win_min}p"

        lines = [
            f"⚡ <b>[STEAM MOVE] {badge}</b>",
            f"• Trận: <b>{html.escape(match_label)}</b> ({span_label})",
        ]
        for it in ordered[:10]:
            p = it.primary_alert
            c = it.counter_alert
            rl = html.escape(str(it.round_label or "Toàn trận"))
            mkt = html.escape(str(it.market_name or ""))
            p_sel = html.escape(str(p.selection_name or ""))
            basis_tag = " [so với mở cửa]" if (not all_opening and getattr(p, "basis", "window_30m") == "opening") else ""
            if c is not None:
                c_sel = html.escape(str(c.selection_name or ""))
                line = (
                    f"• [{rl}] {mkt}: <b>{p_sel}</b> {p.old_odds:.2f}→{p.new_odds:.2f} "
                    f"({p.delta_prob_pct:+.2f}%) | {c_sel} {c.old_odds:.2f}→{c.new_odds:.2f}{basis_tag}"
                )
            else:
                line = (
                    f"• [{rl}] {mkt} → <b>{p_sel}</b>: "
                    f"{p.old_odds:.2f}→{p.new_odds:.2f} ({p.delta_prob_pct:+.2f}%){basis_tag}"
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


_notifier: TelegramNotifier | None = None


def get_telegram_notifier() -> TelegramNotifier:
    global _notifier
    if _notifier is None:
        _notifier = TelegramNotifier()
    return _notifier


def __getattr__(name: str) -> Any:
    if name in {"TELEGRAM_BOT_COMMANDS", "TelegramCommandPoller", "get_telegram_command_poller"}:
        from backend.notifications import commands

        return getattr(commands, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "TELEGRAM_API_BASE",
    "TELEGRAM_BOT_COMMANDS",
    "TelegramCommandPoller",
    "TelegramNotifier",
    "get_telegram_command_poller",
    "get_telegram_notifier",
]
