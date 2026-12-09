"""Opt-in SocketCluster v1 WebSocket listener for instant Raybet settlement notifications."""
from __future__ import annotations

import asyncio
import json
from typing import Any

try:
    import websockets  # type: ignore[import-not-found]
except Exception:
    websockets = None

from backend.config import get_config_store
from backend.db.engine import get_session
from backend.providers.raybet.auth import decode_jwt_claims, load_session_from_disk
from backend.providers.raybet.models import SOCKET_CLUSTER_HOST

SETTLEMENT_EVENTS = {"guess.win", "guess.refund"}


def extract_settlement_trigger(payload: dict[str, Any]) -> tuple[str | None, str | None]:
    """Return (event_name, order_id_or_none) if a SocketCluster frame signals bet settlement."""
    event = str(payload.get("event") or "")
    data = payload.get("data")

    if event == "#publish" and isinstance(data, dict):
        inner = data.get("data")
        if isinstance(inner, dict):
            ev_name = str(inner.get("event") or inner.get("type") or inner.get("action") or "")
            if ev_name in SETTLEMENT_EVENTS:
                oid = inner.get("order_id") or inner.get("id") or inner.get("orderId")
                return ev_name, (str(oid) if oid else None)
            if "win" in inner or "refund" in inner:
                oid = inner.get("order_id") or inner.get("id") or inner.get("orderId")
                return "guess.win", (str(oid) if oid else None)
        return None, None

    if event in SETTLEMENT_EVENTS:
        oid = None
        if isinstance(data, dict):
            raw_id = data.get("order_id") or data.get("id") or data.get("orderId")
            oid = str(raw_id) if raw_id else None
        return event, oid

    return None, None


class RaybetSocketListener:
    """Resilient, opt-in SocketCluster v1 client for private R.<user_id> settlement pushes."""

    def __init__(self, url: str = SOCKET_CLUSTER_HOST) -> None:
        self.url = url
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._connected = False
        self._cid = 0

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def is_connected(self) -> bool:
        return self._connected

    def _next_cid(self) -> int:
        self._cid += 1
        return self._cid

    def start(self) -> bool:
        if self.is_running:
            return True
        cfg = get_config_store().settings
        if not bool(getattr(cfg, "socketcluster_enabled", False)):
            return False
        if websockets is None:
            return False
        session = load_session_from_disk(cfg.data_dir)
        if not session.jwt:
            return False
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(self._run_loop(), name="raybet-socketcluster-listener")
        return True

    async def stop(self) -> None:
        self._stop_event.set()
        self._connected = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    def _resolve_user_id(self, session_user_id: int | None, jwt_token: str) -> int | None:
        if session_user_id:
            return int(session_user_id)
        claims = decode_jwt_claims(jwt_token)
        for key in ("id", "user_id", "uid", "sub"):
            val = claims.get(key)
            if val is not None and str(val).isdigit():
                return int(str(val))
        return None

    async def _run_loop(self) -> None:
        backoff = 2.0
        while not self._stop_event.is_set():
            cfg = get_config_store().settings
            if not bool(getattr(cfg, "socketcluster_enabled", False)):
                await self._sleep_cancelable(10.0)
                continue
            session = load_session_from_disk(cfg.data_dir)
            if not session.jwt or websockets is None:
                await self._sleep_cancelable(15.0)
                continue

            try:
                await self._connect_once(
                    jwt_token=session.jwt,
                    auth_token=session.socket_auth_token or None,
                    user_id=self._resolve_user_id(session.user_id, session.jwt),
                )
                backoff = 2.0
            except asyncio.CancelledError:
                raise
            except Exception:
                self._connected = False
                await self._sleep_cancelable(backoff)
                backoff = min(60.0, backoff * 2.0)

    async def _sleep_cancelable(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    async def _connect_once(
        self,
        *,
        jwt_token: str,
        auth_token: str | None,
        user_id: int | None,
    ) -> None:
        assert websockets is not None
        headers = {
            "Origin": "https://www.rbvn6.com",
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
        }
        async with websockets.connect(
            self.url,
            additional_headers=headers,
            ping_interval=None,
            open_timeout=15.0,
            close_timeout=5.0,
        ) as ws:
            self._connected = True
            self._cid = 0
            await ws.send(json.dumps({
                "event": "#handshake",
                "data": {"authToken": auth_token},
                "cid": self._next_cid(),
            }))
            await ws.send(json.dumps({
                "event": "user.login",
                "data": {"token": jwt_token},
                "cid": self._next_cid(),
            }))
            if user_id:
                await ws.send(json.dumps({
                    "event": "#subscribe",
                    "data": {"channel": f"R.{user_id}"},
                    "cid": self._next_cid(),
                }))

            while not self._stop_event.is_set():
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=30.0)
                except asyncio.TimeoutError:
                    continue
                reply = await self.handle_raw_message(raw if isinstance(raw, str) else raw.decode("utf-8", "ignore"))
                if reply is not None:
                    await ws.send(reply)
        self._connected = False

    async def handle_raw_message(self, raw_text: str) -> str | None:
        """Process a SocketCluster v1 text frame; returns pong frame '#2' when needed."""
        text = (raw_text or "").strip()
        if not text:
            return None
        if text == "#1":
            return "#2"
        try:
            payload = json.loads(text)
        except Exception:
            return None
        if not isinstance(payload, dict):
            return None

        ev_name, order_id = extract_settlement_trigger(payload)
        if ev_name is not None:
            await self._trigger_settlement(order_id=order_id)
        return None

    async def _trigger_settlement(self, *, order_id: str | None = None) -> list[dict[str, Any]]:
        from backend.autobet.settlement import auto_settle_pending_bets, settle_single_bet_by_order_id

        async with get_session() as session:
            if order_id:
                single = await settle_single_bet_by_order_id(session, order_id)
                if single is not None:
                    return [single]
            return await auto_settle_pending_bets(session)


_listener: RaybetSocketListener | None = None


def get_socket_listener() -> RaybetSocketListener:
    global _listener
    if _listener is None:
        _listener = RaybetSocketListener()
    return _listener
