from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from backend.providers.raybet.auth import DEFAULT_DATA_DIR
from backend.providers.raybet.client import RaybetClient
from backend.providers.raybet.i18n_catalog import (
    FALLBACK_VI_NAMES,
    calc_stake_limits_k,
    map_stage_to_round,
)
from backend.providers.raybet.market_normalizer import format_selection_label, parse_teams
from backend.providers.raybet.models import (
    GAME_API_MIRRORS,
    BetExecutionResult,
    BetSelectionPreview,
    LiveExecutionDisabledError,
    RaybetBetRejectedError,
    RaybetBlockedError,
    RaybetTeam,
)


def build_single_order_payload(
    raw_match: dict[str, Any],
    raw_odds_item: dict[str, Any],
    stake_k: int,
    min_stake_k: float,
    max_stake_k: float,
    market_name_vi: str,
    selection_name_vi: str,
) -> dict[str, Any]:
    odds_val = float(raw_odds_item.get("odds") or 0.0)
    odds_id = int(raw_odds_item.get("odds_id") or raw_odds_item.get("id") or 0)
    bonus = round(stake_k * odds_val, 2)
    is_live = int(raw_match.get("status") or 1) == 2
    match_short = str(raw_match.get("match_short_name") or raw_match.get("match_name") or "")
    title = f"{market_name_vi}\n{selection_name_vi}"

    order_detail = dict(raw_odds_item)
    order_detail.update(
        {
            "enable_parlay": int(raw_match.get("enable_parlay") or 0),
            "game_id": int(raw_match.get("game_id") or 70),
            "start_time": str(raw_match.get("start_time") or ""),
            "title": title,
            "match_name": match_short,
            "isLive": is_live,
        }
    )
    return {
        "total_stake": str(int(stake_k)),
        "total_bet_bonus": f"{bonus:.2f}",
        "order": [
            {
                "number": 1,
                "oddsId": odds_id,
                "title": title,
                "order_type": 0,
                "stake": int(stake_k),
                "bet_bonus": bonus,
                "order_detail": order_detail,
                "betMin": int(min_stake_k),
                "betMax": int(max_stake_k),
            }
        ],
    }


class RaybetBettor:
    def __init__(
        self,
        proxy_url: str | None = None,
        data_dir: Path = DEFAULT_DATA_DIR,
        allow_live_execution: bool = False,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.proxy_url = proxy_url or None
        self.data_dir = data_dir
        self.default_allow_live = bool(allow_live_execution)
        self._http_client = http_client

    async def preview_selection(
        self,
        match_id: str | int,
        market_id: str | int,
        selection_id: str | int,
    ) -> tuple[BetSelectionPreview, dict[str, Any], dict[str, Any]]:
        async with RaybetClient(
            proxy_url=self.proxy_url, data_dir=self.data_dir, http_client=self._http_client
        ) as client:
            raw_match = await client.get_raw_match_odds(match_id)
            i18n = await client.get_i18n()
            exrate = await client.get_vnd_exrate()
            user_max_stake_pct = 0.0
            user_max_bonus_k = 0.0
            if client.auth.session.jwt:
                try:
                    prof = await client.get_account_profile()
                    user_max_stake_pct = prof.max_stake_pct
                    user_max_bonus_k = prof.max_bonus_k
                except Exception:
                    pass

        target_sid = str(selection_id).replace("sel_", "").strip()
        raw_odds_item = next(
            (
                o
                for o in (raw_match.get("odds") or [])
                if str(o.get("odds_id") or o.get("id") or "") == target_sid
            ),
            None,
        )
        if raw_odds_item is None:
            raise RaybetBetRejectedError(f"Selection {selection_id} not found in match {match_id}.")

        teams = parse_teams(raw_match.get("team") or [])
        team_a = next((t for t in teams if t.pos == 1), teams[0] if teams else RaybetTeam(team_id=0, pos=1, name="Team A"))
        team_b = next((t for t in teams if t.pos == 2), teams[1] if len(teams) > 1 else RaybetTeam(team_id=0, pos=2, name="Team B"))
        team_by_id = {team_a.team_id: team_a, team_b.team_id: team_b}

        en_tpl = str(raw_odds_item.get("group_short_name") or raw_odds_item.get("group_name") or "")
        vi_tpl = i18n.get(en_tpl) or FALLBACK_VI_NAMES.get(en_tpl) or en_tpl
        market_vi = vi_tpl.replace("$T1", team_a.name).replace("$T2", team_b.name).strip()
        tag = str(raw_odds_item.get("tag") or "")
        sel_vi, _ln, _side = format_selection_label(
            tag,
            str(raw_odds_item.get("value") or ""),
            str(raw_odds_item.get("name") or ""),
            int(raw_odds_item.get("team_id") or 0),
            team_a,
            team_b,
            team_by_id,
        )
        r_key, round_label = map_stage_to_round(raw_odds_item.get("match_stage"))
        odds_val = float(raw_odds_item.get("odds") or 0.0)
        raw_match_status = int(raw_match.get("status") or 1)
        is_live = raw_match_status == 2
        min_k, max_k, _ = calc_stake_limits_k(
            raw_odds_item.get("bet_limit"),
            exrate=exrate,
            decimal_odds=odds_val,
            is_live=is_live,
            user_max_stake_pct=user_max_stake_pct,
            user_max_bonus_k=user_max_bonus_k,
        )
        is_suspended = int(raw_odds_item.get("status") or 0) != 1 or raw_match_status not in (1, 2)
        preview = BetSelectionPreview(
            match_id=str(match_id),
            market_id=str(market_id or f"mkt_{r_key}_{raw_odds_item.get('odds_group_id')}"),
            selection_id=str(selection_id),
            round_label=round_label,
            market_name_vi=market_vi,
            selection_name_vi=sel_vi,
            live_odds=odds_val,
            decimal_odds=odds_val,
            is_suspended=is_suspended,
            min_stake_k=min_k,
            max_stake_k=max_k,
            match_status="live" if is_live else "pre_match",
        )
        return preview, raw_match, raw_odds_item

    async def place_bet(
        self,
        match_id: str | int,
        market_id: str | int,
        selection_id: str | int,
        stake_k: float,
        expected_odds: float,
        max_odds_drift_pct: float = 3.0,
        dry_run: bool = True,
        allow_live_execution: bool = False,
    ) -> BetExecutionResult:
        live_unlocked = bool(allow_live_execution or self.default_allow_live)
        if not dry_run and not live_unlocked:
            raise LiveExecutionDisabledError(
                "Live bet execution is locked (allow_live_execution=False). No order sent to Raybet."
            )

        stake_int = int(round(float(stake_k)))
        if abs(float(stake_k) - stake_int) > 1e-6 or stake_int <= 0:
            raise RaybetBetRejectedError(f"Raybet requires positive integer VND(K) stakes; got {stake_k}.")

        preview, raw_match, raw_odds_item = await self.preview_selection(match_id, market_id, selection_id)
        if preview.is_suspended:
            raise RaybetBetRejectedError(f"Selection {selection_id} is currently suspended/locked on Raybet.")
        if stake_int < int(preview.min_stake_k) or stake_int > int(preview.max_stake_k):
            raise RaybetBetRejectedError(
                f"Stake {stake_int} K outside Raybet market limits [{int(preview.min_stake_k)}, {int(preview.max_stake_k)}] K."
            )
        drift_pct = abs(preview.live_odds - expected_odds) / max(expected_odds, 1e-6) * 100.0
        if drift_pct > max_odds_drift_pct:
            raise RaybetBetRejectedError(
                f"Live odds {preview.live_odds} drifted {drift_pct:.2f}% from expected {expected_odds} (max {max_odds_drift_pct}%)."
            )

        payload = build_single_order_payload(
            raw_match=raw_match,
            raw_odds_item=raw_odds_item,
            stake_k=stake_int,
            min_stake_k=preview.min_stake_k,
            max_stake_k=preview.max_stake_k,
            market_name_vi=preview.market_name_vi,
            selection_name_vi=preview.selection_name_vi,
        )
        payout_k = round(stake_int * preview.live_odds, 2)

        if dry_run:
            return BetExecutionResult(
                executed=False,
                dry_run=True,
                mode="dry_run",
                order_id=None,
                match_id=str(match_id),
                market_id=str(market_id),
                selection_id=str(selection_id),
                stake_k=stake_int,
                executed_odds=preview.live_odds,
                potential_payout_k=payout_k,
                serialized_order_payload=payload,
                message=f"Dry-Run verified live odds {preview.live_odds:.2f}; zero real money deducted.",
            )

        return await self._submit_live_order(match_id, market_id, selection_id, stake_int, preview.live_odds, payout_k, payload)

    async def _submit_live_order(
        self,
        match_id: str | int,
        market_id: str | int,
        selection_id: str | int,
        stake_int: int,
        live_odds: float,
        payout_k: float,
        payload: dict[str, Any],
    ) -> BetExecutionResult:
        async with RaybetClient(
            proxy_url=self.proxy_url, data_dir=self.data_dir, http_client=self._http_client
        ) as client:
            prof = await client.get_account_profile()
            if stake_int > prof.balance_k:
                raise RaybetBetRejectedError(f"Insufficient Raybet balance ({prof.balance_k:.2f} K < {stake_int} K).")
            http = client._ensure_client()
            headers = {
                **client.auth.auth_headers(client.lang),
                "Content-Type": "application/x-www-form-urlencoded",
            }
            resp = await http.post(
                f"{GAME_API_MIRRORS[0]}/order",
                data={"order": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))},
                headers=headers,
            )
            if resp.status_code == 403:
                raise RaybetBlockedError("HTTP 403 on POST /v2/order")
            body = resp.json()
            code = body.get("code")
            if code == 501:
                raise RaybetBetRejectedError(f"Raybet rejected order due to server-side odds update (501): {body.get('result')}")
            if code != 200 or not body.get("result"):
                raise RaybetBetRejectedError(f"Raybet POST /v2/order failed (code={code}, desc={body.get('desc')})")
            new_balance = float(body["result"])
            recent = await client.get_bet_history(status=0, page=1)
            latest_oid = str(recent[0].get("id") or recent[0].get("order_id") or "") if recent else None

        return BetExecutionResult(
            executed=True,
            dry_run=False,
            mode="live",
            order_id=latest_oid,
            match_id=str(match_id),
            market_id=str(market_id),
            selection_id=str(selection_id),
            stake_k=stake_int,
            executed_odds=live_odds,
            potential_payout_k=payout_k,
            updated_balance_k=new_balance,
            serialized_order_payload=payload,
            message=f"Live bet placed ({stake_int} K @ {live_odds:.2f}); updated balance {new_balance:.2f} K.",
        )


async def preview_bet_selection(
    match_id: str | int,
    market_id: str | int,
    selection_id: str | int,
    proxy_url: str | None = None,
    data_dir: Path = DEFAULT_DATA_DIR,
) -> BetSelectionPreview:
    bettor = RaybetBettor(proxy_url=proxy_url, data_dir=data_dir)
    preview, _, _ = await bettor.preview_selection(match_id, market_id, selection_id)
    return preview


check_selection_odds = preview_bet_selection
get_selection_preview = preview_bet_selection

from backend.providers.raybet.settlement import fetch_bet_settlements  # noqa: E402

