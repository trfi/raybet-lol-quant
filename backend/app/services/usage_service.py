"""AI token & USD cost persistence sink and aggregation service (LLM + Gemini Decision 2)."""
from __future__ import annotations

import asyncio
import importlib
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.engine import get_session
from backend.db.repository import insert_ai_usage_log, list_ai_usage_logs
from backend.scheduler.events import format_iso_utc

_sink_registered = False
_pending_tasks: set[asyncio.Task[Any]] = set()


def _event_to_dict(event: Any) -> dict[str, Any]:
    if isinstance(event, dict):
        return event
    if hasattr(event, "model_dump"):
        return event.model_dump()
    if hasattr(event, "__dict__"):
        return dict(event.__dict__)
    return {}


async def persist_usage_event(event: Any) -> None:
    payload = _event_to_dict(event)
    if not payload:
        return
    try:
        async with get_session() as session:
            await insert_ai_usage_log(session, payload)
    except Exception:
        pass


def _usage_sink_callback(event: Any) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(persist_usage_event(event))
    _pending_tasks.add(task)
    task.add_done_callback(_pending_tasks.discard)


def install_usage_sink() -> bool:
    global _sink_registered
    if _sink_registered:
        return True
    try:
        mod = importlib.import_module("backend.engine")
        reg = getattr(mod, "register_usage_sink", None)
        if reg is not None:
            reg(persist_usage_event)
            _sink_registered = True
            return True
    except Exception:
        pass
    return False


async def flush_pending_usage_writes() -> None:
    if _pending_tasks:
        await asyncio.gather(*list(_pending_tasks), return_exceptions=True)


async def get_ai_usage_summary(session: AsyncSession) -> dict[str, Any]:
    await flush_pending_usage_writes()
    rows = await list_ai_usage_logs(session, limit=5000)
    cutoff_24h = datetime.now(timezone.utc) - timedelta(hours=24)

    total_cost = 0.0
    total_tokens = 0
    last_24h_cost = 0.0
    llm_agg = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "cost_usd": 0.0}
    jev_agg = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "question_count": 0, "cost_usd": 0.0}
    by_model_map: dict[tuple[str, str], dict[str, Any]] = defaultdict(
        lambda: {"calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "question_count": 0, "cost_usd": 0.0}
    )

    for r in rows:
        total_cost += r.cost_usd
        total_tokens += r.total_tokens
        created = r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=timezone.utc)
        if created >= cutoff_24h:
            last_24h_cost += r.cost_usd

        if r.provider == "jev":
            jev_agg["calls"] += 1
            jev_agg["input_tokens"] += r.input_tokens
            jev_agg["output_tokens"] += r.output_tokens
            jev_agg["total_tokens"] += r.total_tokens
            jev_agg["question_count"] += r.question_count
            jev_agg["cost_usd"] += r.cost_usd
        else:
            llm_agg["calls"] += 1
            llm_agg["input_tokens"] += r.input_tokens
            llm_agg["output_tokens"] += r.output_tokens
            llm_agg["total_tokens"] += r.total_tokens
            llm_agg["cost_usd"] += r.cost_usd

        mb = by_model_map[(r.provider, r.model or "unknown")]
        mb["calls"] += 1
        mb["input_tokens"] += r.input_tokens
        mb["output_tokens"] += r.output_tokens
        mb["total_tokens"] += r.total_tokens
        mb["question_count"] += r.question_count
        mb["cost_usd"] += r.cost_usd

    llm_agg["cost_usd"] = round(llm_agg["cost_usd"], 6)
    jev_agg["cost_usd"] = round(jev_agg["cost_usd"], 6)

    by_model = [
        {
            "provider": prov,
            "model": mdl,
            "calls": agg["calls"],
            "input_tokens": agg["input_tokens"],
            "output_tokens": agg["output_tokens"],
            "total_tokens": agg["total_tokens"],
            "question_count": agg["question_count"],
            "cost_usd": round(agg["cost_usd"], 6),
        }
        for (prov, mdl), agg in sorted(by_model_map.items(), key=lambda kv: (-kv[1]["cost_usd"], kv[0]))
    ]

    recent_logs = [
        {
            "id": r.id,
            "created_at": format_iso_utc(r.created_at),
            "provider": r.provider,
            "model": r.model,
            "call_type": r.call_type,
            "match_id": r.match_id,
            "input_tokens": r.input_tokens,
            "output_tokens": r.output_tokens,
            "total_tokens": r.total_tokens,
            "question_count": r.question_count,
            "cost_usd": round(r.cost_usd, 6),
            "cost_source": r.cost_source,
            "latency_ms": r.latency_ms,
        }
        for r in rows[:50]
    ]

    return {
        "total_cost_usd": round(total_cost, 6),
        "total_tokens": total_tokens,
        "total_calls": len(rows),
        "last_24h_cost_usd": round(last_24h_cost, 6),
        "by_provider": {"llm": llm_agg, "jev": jev_agg},
        "by_model": by_model,
        "recent_logs": recent_logs,
    }
