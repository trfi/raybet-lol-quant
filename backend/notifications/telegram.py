"""Async Telegram Bot alert client with anti-spam cooldown deduplication."""
from __future__ import annotations

import html
import time
from typing import Any

import httpx

from backend.config import get_config_store

TELEGRAM_API_BASE = "https://api.telegram.org"
SESSION_EXPIRY_COOLDOWN_SEC = 30 * 60
RISK_ALERT_COOLDOWN_SEC = 60 * 60


class TelegramNotifier:
    def __init__(self) -> None:
        self._last_sent: dict[str, float] = {}
        self._session_expired_alerted: bool = False

    def reset_session_expiry_cooldown(self) -> None:
        self._last_sent.pop("SESSION_EXPIRED", None)

    async def send_message(self, html_text: str, *, force: bool = False) -> tuple[bool, str]:
        store = get_config_store()
        cfg = store.settings
        if not force and not cfg.telegram_enabled:
            return False, "Telegram alerts disabled"
        token = (cfg.telegram_bot_token or "").strip()
        chat_id = (cfg.telegram_chat_id or "").strip()
        if not token or not chat_id:
            return False, "Thiếu Telegram Bot Token hoặc Chat ID"

        url = f"{TELEGRAM_API_BASE}/bot{token}/sendMessage"
        payload = {
            "chat_id": chat_id,
            "text": html_text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        try:
            async with httpx.AsyncClient(proxy=store.effective_proxy(), timeout=12.0) as client:
                resp = await client.post(url, json=payload)
            if resp.status_code == 200 and resp.json().get("ok"):
                return True, "Đã gửi tin nhắn Telegram thành công"
            desc = resp.json().get("description", resp.text) if resp.text else f"HTTP {resp.status_code}"
            return False, f"Telegram từ chối ({resp.status_code}): {desc}"
        except Exception as exc:
            return False, f"Lỗi kết nối Telegram: {exc}"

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


_notifier: TelegramNotifier | None = None


def get_telegram_notifier() -> TelegramNotifier:
    global _notifier
    if _notifier is None:
        _notifier = TelegramNotifier()
    return _notifier
