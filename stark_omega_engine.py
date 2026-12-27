import math
import os
import sqlite3
import time
from contextlib import contextmanager
from typing import Any, Dict, List


REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_PATH = os.path.join(REPO_ROOT, "stark_omega_brain.db")


def _finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def _required_text(value: str, name: str, max_length: int = 2000) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    cleaned = value.strip()
    if len(cleaned) > max_length:
        raise ValueError(f"{name} must be at most {max_length} characters")
    return cleaned


class StarkOmegaMemory:
    """SQLite reflection store; reflection success is not a trading win rate."""

    def __init__(self, db_path: str = DEFAULT_DB_PATH):
        self.db_path = os.path.abspath(os.fspath(db_path))
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self._init_db()

    def _connect(self):
        return sqlite3.connect(self.db_path, timeout=10)

    @contextmanager
    def _connection(self):
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self):
        with self._connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS reflections (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp REAL NOT NULL,
                    context TEXT NOT NULL,
                    action_taken TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    reward_score REAL NOT NULL,
                    lesson_learned TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_reflections_timestamp "
                "ON reflections(timestamp DESC)"
            )

    def store_reflection(
        self, context: str, action: str, outcome: str, score: float, lesson: str
    ):
        context = _required_text(context, "context")
        action = _required_text(action, "action", 500)
        outcome = _required_text(outcome, "outcome")
        lesson = _required_text(lesson, "lesson")
        score = _finite_number(score, "score")
        if not -1.0 <= score <= 1.0:
            raise ValueError("score must be between -1 and 1")

        with self._connection() as conn:
            conn.execute(
                """
                INSERT INTO reflections
                    (timestamp, context, action_taken, outcome, reward_score, lesson_learned)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (time.time(), context, action, outcome, score, lesson),
            )

    @staticmethod
    def _validate_limit(limit: int, name: str) -> int:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ValueError(f"{name} must be an integer between 1 and 1000")
        return limit

    def get_recent_lessons(self, limit: int = 10) -> List[Dict[str, Any]]:
        limit = self._validate_limit(limit, "limit")
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT timestamp, context, action_taken, outcome, reward_score, lesson_learned
                FROM reflections ORDER BY timestamp DESC, id DESC LIMIT ?
                """,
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

    def get_positive_reflection_rate(self, window: int = 20) -> float:
        """Fraction of positive reflection scores; this is not a strategy win rate."""
        window = self._validate_limit(window, "window")
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT reward_score FROM reflections ORDER BY timestamp DESC, id DESC LIMIT ?",
                (window,),
            ).fetchall()
        if not rows:
            return 0.5  # neutral prior for the sizing heuristic
        return sum(1 for row in rows if row[0] > 0) / len(rows)

    def get_win_rate(self, window: int = 20) -> float:
        """Backward-compatible alias; returns reflection success rate, not trade win rate."""
        return self.get_positive_reflection_rate(window)


class StarkOmegaEngine:
    """Experimental reflection, regime, MTF, and virtual-risk helper."""

    def __init__(self, agent_name: str = "Stark-Omega-Prime", db_path: str = DEFAULT_DB_PATH):
        self.agent_name = _required_text(agent_name, "agent_name", 100)
        self.memory = StarkOmegaMemory(db_path=db_path)

    def evaluate_and_evolve(self, context: str, action: str, outcome: str, success: bool):
        if not isinstance(success, bool):
            raise ValueError("success must be a boolean")
        score = 1.0 if success else -0.5
        lesson = f"Action '{action}' in '{context}' -> '{outcome}'."
        self.memory.store_reflection(context, action, outcome, score, lesson)
        return {"score": score, "lesson": lesson}

    def detect_market_regime(self, adx: float, bb_width: float) -> str:
        adx = _finite_number(adx, "adx")
        bb_width = _finite_number(bb_width, "bb_width")
        if not 0 <= adx <= 100 or bb_width < 0:
            raise ValueError("adx must be 0..100 and bb_width must be non-negative")
        if adx >= 25 and bb_width > 0.02:
            return "TRENDING"
        if adx < 20 and bb_width < 0.015:
            return "SIDEWAYS"
        return "NORMAL"

    def check_mtf_confluence(self, tf_1m: str, tf_5m: str, tf_15m: str) -> bool:
        signals = [value.upper().strip() if isinstance(value, str) else "" for value in
                   (tf_1m, tf_5m, tf_15m)]
        return all(value == "BUY" for value in signals) or all(
            value == "SELL" for value in signals
        )

    def calculate_position_size(
        self, balance: float, base_risk_pct: float = 0.02, atr_pct: float = 0.01
    ) -> float:
        """Return a capped virtual risk budget, not an exchange order quantity."""
        balance = _finite_number(balance, "balance")
        base_risk_pct = _finite_number(base_risk_pct, "base_risk_pct")
        atr_pct = _finite_number(atr_pct, "atr_pct")
        if balance < 0:
            raise ValueError("balance must be non-negative")
        if not 0 < base_risk_pct <= 0.05:
            raise ValueError("base_risk_pct must be in (0, 0.05]")
        if not 0 < atr_pct <= 1:
            raise ValueError("atr_pct must be in (0, 1]")

        reflection_rate = self.memory.get_positive_reflection_rate(window=20)
        confidence_mult = 0.5 + reflection_rate
        vol_adj = min(1.0 / max(atr_pct * 100, 0.5), 1.5)
        risk_amount = balance * base_risk_pct * confidence_mult * vol_adj
        return round(min(risk_amount, balance * 0.05), 4)

    def get_dashboard_stats(self) -> Dict[str, Any]:
        reflection_rate = self.memory.get_positive_reflection_rate(20)
        return {
            "agent": self.agent_name,
            "positive_reflection_rate_last_20": round(reflection_rate * 100, 2),
            "recent_lessons": self.memory.get_recent_lessons(10),
        }


if __name__ == "__main__":
    engine = StarkOmegaEngine()
    print("[TEST] Regime:", engine.detect_market_regime(adx=28, bb_width=0.03))
    print("[TEST] MTF Confluence:", engine.check_mtf_confluence("BUY", "BUY", "BUY"))
    print("[TEST] Virtual risk budget (1000 balance):", engine.calculate_position_size(1000.0))
