from __future__ import annotations

import asyncio
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx

from backend.providers.raybet.credentials import DEFAULT_DATA_DIR
from backend.providers.raybet.models import RaybetMatchStatus


def _field(item: Any, key: str, default: Any = "") -> Any:
    if isinstance(item, dict):
        val = item.get(key, default)
    else:
        val = getattr(item, key, default)
    return default if val is None else val


def _clean_sid(raw_sid: Any) -> str:
    return str(raw_sid or "").replace("sel_", "").strip()


def _resolve_live_order_record(order: dict[str, Any]) -> dict[str, Any] | None:
    st = int(order.get("status") if order.get("status") is not None else -1)
    details = order.get("detail") if isinstance(order.get("detail"), list) else []
    leg = details[0] if details and isinstance(details[0], dict) else {}
    leg_odds = float(leg.get("odds") or 0.0) or None

    if st == 4:
        return {"status": "void", "settled_odds": leg_odds, "reason": "Đơn LIVE bị hoàn/hủy trên Raybet (order.status=4)"}
    if st != 1:
        return None

    win_code = int(order.get("win") if order.get("win") is not None else leg.get("win", -1))
    total_stake = float(order.get("total_stake") or 0.0)
    total_bonus = float(order.get("total_bonus") or 0.0)

    if win_code in (2, 99):
        return {"status": "void", "settled_odds": leg_odds, "reason": f"Đơn LIVE hoàn tiền trên Raybet (win={win_code})"}
    if win_code == 1:
        eff_odds = round(total_bonus / total_stake, 4) if (total_stake > 0 and total_bonus > 0) else leg_odds
        return {"status": "won", "settled_odds": eff_odds, "reason": "Đơn LIVE quyết toán THẮNG (/v2/order)"}
    if win_code == 0:
        if total_stake > 0 and abs(total_bonus - total_stake) < 1e-2:
            return {"status": "void", "settled_odds": 1.0, "reason": "Đơn LIVE hoàn vốn hòa kèo (/v2/order)"}
        return {"status": "lost", "settled_odds": leg_odds, "reason": "Đơn LIVE quyết toán THUA (/v2/order)"}
    return None


def _resolve_odds_item_settlement(raw_match: dict[str, Any], target_sid: str) -> dict[str, Any] | None:
    match_status = int(raw_match.get("status") if raw_match.get("status") is not None else 1)
    if match_status == int(RaybetMatchStatus.CANCELLED):
        return {"status": "void", "settled_odds": None, "reason": f"Trận đấu {raw_match.get('id')} bị hủy trên Raybet"}

    odds_list = raw_match.get("odds") if isinstance(raw_match.get("odds"), list) else []
    item = next(
        (o for o in odds_list if str(o.get("odds_id") or o.get("id") or "").strip() == target_sid),
        None,
    )
    if not isinstance(item, dict):
        return None

    sel_status = int(item.get("status") if item.get("status") is not None else 0)
    win_code = int(item.get("win") if item.get("win") is not None else -1)

    if sel_status == 99 or win_code in (2, 99):
        return {
            "status": "void",
            "settled_odds": None,
            "reason": f"Lựa chọn {target_sid} hoàn/hủy trên Raybet (status={sel_status}, win={win_code})",
        }
    if win_code == 1:
        return {"status": "won", "settled_odds": None, "reason": f"Kèo {target_sid} quyết toán THẮNG trên Raybet (win=1)"}
    if win_code == 0 and (sel_status == 5 or match_status == int(RaybetMatchStatus.FINISHED)):
        return {"status": "lost", "settled_odds": None, "reason": f"Kèo {target_sid} quyết toán THUA trên Raybet (win=0)"}
    return None


async def fetch_bet_settlements(
    pending_bets: list[dict[str, Any]],
    proxy_url: str | None = None,
    data_dir: Path = DEFAULT_DATA_DIR,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, dict[str, Any]]:
    """Read-only lookup of settled Live orders (/v2/order) and Dry-Run selections (/v2/odds)."""
    if not pending_bets:
        return {}

    from backend.providers.raybet.client import RaybetClient, RaybetMatchListType

    resolved: dict[str, dict[str, Any]] = {}
    async with RaybetClient(proxy_url=proxy_url, data_dir=data_dir, http_client=http_client) as client:
        # 1. Check authenticated settled/returned order history for any live orders
        has_live = any(
            str(_field(b, "mode", "")).lower() == "live" or bool(_field(b, "raybet_order_id", ""))
            for b in pending_bets
        )
        if has_live and client.auth.session.has_credentials:
            orders_by_id: dict[str, dict[str, Any]] = {}
            orders_by_sel: dict[tuple[str, str], dict[str, Any]] = {}
            try:
                settled_p1, void_p1 = await asyncio.gather(
                    client.get_bet_history(status=1, page=1),
                    client.get_bet_history(status=4, page=1),
                )
                for ord_item in [*settled_p1, *void_p1]:
                    if not isinstance(ord_item, dict):
                        continue
                    for id_key in ("id", "order_id", "order_number"):
                        if ord_item.get(id_key):
                            orders_by_id[str(ord_item[id_key])] = ord_item
                    legs = ord_item.get("detail") if isinstance(ord_item.get("detail"), list) else []
                    if len(legs) == 1 and isinstance(legs[0], dict):
                        m_id = str(legs[0].get("match_id") or "")
                        o_id = str(legs[0].get("odds_id") or legs[0].get("id") or "")
                        if m_id and o_id:
                            orders_by_sel.setdefault((m_id, o_id), ord_item)
            except Exception:
                pass

            for bet in pending_bets:
                bid = str(_field(bet, "bet_id", "")).strip()
                if not bid:
                    continue
                roid = str(_field(bet, "raybet_order_id", "")).strip()
                mid = str(_field(bet, "match_id", "")).strip()
                sid = _clean_sid(_field(bet, "selection_id", ""))
                matched_order = orders_by_id.get(roid) if roid else None
                if matched_order is None and roid:
                    try:
                        detail_obj = await client.get_order_detail(roid)
                        if detail_obj:
                            matched_order = detail_obj
                    except Exception:
                        pass
                if matched_order is None and str(_field(bet, "mode", "")).lower() == "live" and mid and sid:
                    matched_order = orders_by_sel.get((mid, sid))
                if matched_order is not None:
                    verdict = _resolve_live_order_record(matched_order)
                    if verdict is not None:
                        resolved[bid] = verdict

        # 2. Check /v2/odds (and finished match list fallback) for Dry-Run & remaining pending bets
        by_match: dict[str, list[Any]] = defaultdict(list)
        for bet in pending_bets:
            bid = str(_field(bet, "bet_id", "")).strip()
            mid = str(_field(bet, "match_id", "")).strip()
            sid = _clean_sid(_field(bet, "selection_id", ""))
            if bid and bid not in resolved and mid and sid:
                by_match[mid].append((bid, sid))

        if by_match:
            sem = asyncio.Semaphore(5)

            async def _fetch_match_raw(mid: str) -> tuple[str, dict[str, Any] | None]:
                async with sem:
                    try:
                        return mid, await client.get_raw_match_odds(mid)
                    except Exception:
                        return mid, None

            fetched = dict(await asyncio.gather(*(_fetch_match_raw(m) for m in by_match)))
            missing_mids = {m for m, payload in fetched.items() if payload is None}
            if missing_mids:
                try:
                    fin_raw = await client.get_matches(RaybetMatchListType.FINISHED, game_id=None)
                    for item in fin_raw:
                        m_str = str(item.get("id") or "")
                        if m_str in missing_mids:
                            fetched[m_str] = item
                except Exception:
                    pass

            for mid, pairs in by_match.items():
                raw_match = fetched.get(mid)
                if not isinstance(raw_match, dict):
                    continue
                for bid, sid in pairs:
                    verdict = _resolve_odds_item_settlement(raw_match, sid)
                    if verdict is not None:
                        resolved[bid] = verdict

    return resolved
