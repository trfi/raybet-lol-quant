"""24/7 Auto-Betting engine with 3 hard bankroll safety locks and auto-settlement."""
from backend.autobet.engine import AutoBetEngine, get_autobet_engine
from backend.autobet.settlement import auto_settle_pending_bets

__all__ = ["AutoBetEngine", "get_autobet_engine", "auto_settle_pending_bets"]
