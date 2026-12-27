import math
import os
import sqlite3
import time
from contextlib import closing
from typing import Any, Dict, List


DEFAULT_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stark_omega_brain.db")


class StarkOmegaMemory:
    """SQLite reflection store used by the experimental Omega helper."""

    def __init__(self, db_path: str = DEFAULT_DB_PATH):
        self.db_path = os.path.abspath(db_path)
        parent = os.path.dirname(self.db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._init_db()

    def _connect(self):
        return sqlite3.connect(self.db_path, timeout=10)

    def _init_db(self):
        with closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS reflections (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        timestamp REAL NOT NULL,
                        context TEXT NOT NULL,
                        action_taken TEXT NOT NULL,
                        outcome TEXT NOT NULL,
                        reward_score REAL NOT NULL,
                        lesson_learned TEXT NOT NULL
                    )
                    """
                )

    @staticmethod
    def _text(value: str, field: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a non-empty string")
        if len(value) > 4000:
            raise ValueError(f"{field} must be at most 4000 characters")
        return value.strip()

    def store_reflection(self, context: str, action: str, outcome: str, score: float, lesson: str):
        context = self._text(context, "context")
        action = self._text(action, "action")
        outcome = self._text(outcome, "outcome")
        lesson = self._text(lesson, "lesson")
        if isinstance(score, bool):
            raise ValueError("score must be a finite number")
        try:
            score = float(score)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("score must be a finite number") from exc
        if not math.isfinite(score):
            raise ValueError("score must be a finite number")
        with closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO reflections
                        (timestamp, context, action_taken, outcome, reward_score, lesson_learned)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (time.time(), context, action, outcome, score, lesson),
                )

    @staticmethod
    def _validate_limit(limit: int, field: str) -> int:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError(f"{field} must be an integer from 1 to 500")
        return limit

    def get_recent_lessons(self, limit: int = 10) -> List[Dict[str, Any]]:
        limit = self._validate_limit(limit, "limit")
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT timestamp, context, action_taken, outcome, reward_score, lesson_learned "
                "FROM reflections ORDER BY timestamp DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {
                "timestamp": row[0],
                "context": row[1],
                "action": row[2],
                "outcome": row[3],
                "score": row[4],
                "lesson": row[5],
            }
            for row in rows
        ]

    def get_win_rate(self, window: int = 20) -> float:
        window = self._validate_limit(window, "window")
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT reward_score FROM reflections ORDER BY timestamp DESC, id DESC LIMIT ?",
                (window,),
            ).fetchall()
        if not rows:
            return 0.5  # Neutral prior; it does not claim observed performance.
        wins = sum(1 for row in rows if float(row[0]) > 0)
        return wins / len(rows)


class StarkOmegaEngine:
    """Experimental reflection/regime helper; not connected to Stark Trader."""

    def __init__(self, agent_name: str = "Stark-Omega-Prime", db_path: str = DEFAULT_DB_PATH):
        self.agent_name = agent_name
        self.memory = StarkOmegaMemory(db_path=db_path)

    def evaluate_and_evolve(self, context: str, action: str, outcome: str, success: bool):
        if not isinstance(success, bool):
            raise ValueError("success must be a boolean")
        lesson = f"Action '{action}' in '{context}' -> '{outcome}'."
        self.memory.store_reflection(context, action, outcome, 1.0 if success else -0.5, lesson)
        return lesson

    @staticmethod
    def _finite(value, field):
        if isinstance(value, bool):
            raise ValueError(f"{field} must be finite")
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"{field} must be finite") from exc
        if not math.isfinite(number):
            raise ValueError(f"{field} must be finite")
        return number

    def detect_market_regime(self, adx: float, bb_width: float) -> str:
        adx = self._finite(adx, "adx")
        bb_width = self._finite(bb_width, "bb_width")
        if adx < 0 or bb_width < 0:
            raise ValueError("adx and bb_width cannot be negative")
        if adx >= 25 and bb_width > 0.02:
            return "TRENDING"
        if adx < 20 and bb_width < 0.015:
            return "SIDEWAYS"
        return "NORMAL"

    def check_mtf_confluence(self, tf_1m: str, tf_5m: str, tf_15m: str) -> bool:
        signals = [str(value).upper() for value in (tf_1m, tf_5m, tf_15m)]
        if any(signal not in {"BUY", "SELL", "HOLD"} for signal in signals):
            raise ValueError("timeframe signals must be BUY, SELL, or HOLD")
        return signals[0] in {"BUY", "SELL"} and signals.count(signals[0]) == 3

    def calculate_position_size(
        self, balance: float, base_risk_pct: float = 0.02, atr_pct: float = 0.01
    ) -> float:
        balance = self._finite(balance, "balance")
        base_risk_pct = self._finite(base_risk_pct, "base_risk_pct")
        atr_pct = self._finite(atr_pct, "atr_pct")
        if balance < 0 or not 0 <= base_risk_pct <= 1 or atr_pct <= 0:
            raise ValueError("balance must be non-negative, risk_pct in [0, 1], and atr_pct positive")
        win_rate = self.memory.get_win_rate(window=20)
        confidence_mult = 0.5 + win_rate
        vol_adj = 1.0 / max(atr_pct * 100, 0.5)
        risk_amount = balance * base_risk_pct * confidence_mult * min(vol_adj, 1.5)
        return round(min(balance, max(risk_amount, 0.0)), 4)

    def get_dashboard_stats(self) -> Dict[str, Any]:
        return {
            "agent": self.agent_name,
            "win_rate_last_20": round(self.memory.get_win_rate(20) * 100, 2),
            "recent_lessons": self.memory.get_recent_lessons(10),
        }


if __name__ == "__main__":
    engine = StarkOmegaEngine()
    print("[TEST] Regime:", engine.detect_market_regime(adx=28, bb_width=0.03))
    print("[TEST] MTF Confluence:", engine.check_mtf_confluence("BUY", "BUY", "BUY"))
    print("[TEST] Position Size (1000$ virtual balance):", engine.calculate_position_size(1000.0))
