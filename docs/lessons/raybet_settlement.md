# Raybet settlement status codes

## Unplayed maps on `/v2/odds` stay `status=4, win=-1` forever

On public Raybet `GET /v2/odds`:
- `status=5` is settled (`win=1` won, `win=0` lost).
- `status=99, win=-1` (or `win in {2, 99}`) is an explicit in-game void (e.g., First Baron in a played game where Baron never spawned).
- `status=4, win=-1` is overloaded:
  - During `pre_match` (`match.status=1`) and `live` (`match.status=2`), Raybet uses `status=4` for closed/locked/superseded lines.
  - After a series ends early (`match.status=3` FINISHED, e.g. 3-0 in BO5 or 2-0 in BO3), unplayed maps (`r4`, `r5` or `r3`) remain `status=4, win=-1` and never transition to `status=5` or `status=99`.

Therefore, **never** map `status=4` blindly to `void`. Only void an unsettled map selection (`win=-1`, or pruned from `odds`) when `match.status == 3` (FINISHED) AND the selection's round index strictly exceeds `max(non-zero round_scores, home_score + away_score, max decided odds match_stage)` (never falling back to `round_hint` when `match_stage` is explicitly non-round like `final`). Single authoritative implementation: `resolve_selection_outcome` + `compute_played_rounds` in `backend/providers/raybet/results.py`, shared with `backend/providers/raybet/settlement.py` and `backend/app/services/match_result_service.py`.
