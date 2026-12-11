"""SSE event bus and shared runtime state for the background pipeline."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def format_iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    aware = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return aware.isoformat().replace("+00:00", "Z")


@dataclass
class ProviderHealth:
    status: str = "unconfigured"
    latency_ms: int = 0
    message: str = "Chưa kiểm tra"
    last_check_at: str = field(default_factory=iso_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "latency_ms": self.latency_ms,
            "message": self.message,
            "last_check_at": self.last_check_at,
        }


@dataclass
class PipelineState:
    running: bool = False
    current_run_id: str | None = None
    current_stage: str = "idle"
    progress_pct: int = 100
    last_run_at: str | None = None
    next_run_at: str | None = None
    last_run_summary: str = "Chưa có lượt quét nào"
    matches_found: int = 0
    signals_generated: int = 0
    providers: dict[str, ProviderHealth] = field(
        default_factory=lambda: {
            "raybet": ProviderHealth(),
            "lol_stats": ProviderHealth(),
            "jev": ProviderHealth(),
            "llm": ProviderHealth(),
        }
    )
    account_balance_k: float | None = None
    account_session_valid: bool | None = None
    token_expires_in_sec: int | None = None
    account_last_synced_at: str | None = None


class PipelineEventBus:
    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self.state = PipelineState()
        self.last_event: dict[str, Any] | None = None

    def publish(self, event: dict[str, Any]) -> None:
        payload = {"timestamp": iso_now(), **event}
        self.last_event = payload
        for q in list(self._subscribers):
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except Exception:
                    pass

    async def subscribe(self) -> AsyncIterator[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
        self._subscribers.add(q)
        try:
            if self.last_event is not None:
                yield self.last_event
            while True:
                try:
                    item = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield item
                except asyncio.TimeoutError:
                    yield {
                        "run_id": self.state.current_run_id or "",
                        "stage": self.state.current_stage,
                        "progress_pct": self.state.progress_pct,
                        "message": "heartbeat",
                        "matches_found": self.state.matches_found,
                        "signals_generated": self.state.signals_generated,
                        "timestamp": iso_now(),
                    }
        finally:
            self._subscribers.discard(q)


_bus: PipelineEventBus | None = None


def get_event_bus() -> PipelineEventBus:
    global _bus
    if _bus is None:
        _bus = PipelineEventBus()
    return _bus
