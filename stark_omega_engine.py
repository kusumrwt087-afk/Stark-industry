import time
import sqlite3
from typing import Dict, Any, List

class StarkOmegaMemory:
    """Long-Term Brain & Memory Store (SQLite)"""
    def __init__(self, db_path: str = "stark_omega_brain.db"):
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS reflections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp REAL,
                context TEXT,
                action_taken TEXT,
                outcome TEXT,
                reward_score REAL,
                lesson_learned TEXT
            )
        ''')
        conn.commit()
        conn.close()

    def store_reflection(self, context: str, action: str, outcome: str, score: float, lesson: str):
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO reflections (timestamp, context, action_taken, outcome, reward_score, lesson_learned)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (time.time(), context, action, outcome, score, lesson))
        conn.commit()
        conn.close()

    def get_recent_lessons(self, limit: int = 10) -> List[Dict[str, Any]]:
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute(
            'SELECT timestamp, context, action_taken, outcome, reward_score, lesson_learned '
            'FROM reflections ORDER BY timestamp DESC LIMIT ?', (limit,)
        )
        rows = cursor.fetchall()
        conn.close()
        return [
            {
                "timestamp": r[0],
                "context": r[1],
                "action": r[2],
                "outcome": r[3],
                "score": r[4],
                "lesson": r[5],
            }
            for r in rows
        ]

    def get_win_rate(self, window: int = 20) -> float:
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('SELECT reward_score FROM reflections ORDER BY timestamp DESC LIMIT ?', (window,))
        rows = cursor.fetchall()
        conn.close()
        if not rows:
            return 0.5
        wins = sum(1 for r in rows if r[0] > 0)
        return wins / len(rows)


class StarkOmegaEngine:
    """Upgraded Self-Improving Engine: Learning + Regime + MTF + Dynamic Risk"""
    def __init__(self, agent_name: str = "Stark-Omega-Prime"):
        self.agent_name = agent_name
        self.memory = StarkOmegaMemory()
        print(f"[+] {self.agent_name} v2.0 (All 5 Upgrades) Initialized!")

    def evaluate_and_evolve(self, context: str, action: str, outcome: str, success: bool):
        score = 1.0 if success else -0.5
        lesson = f"Action '{action}' in '{context}' -> '{outcome}'."
        self.memory.store_reflection(context, action, outcome, score, lesson)
        print(f"[⚡] Learned: {lesson}")

    def detect_market_regime(self, adx: float, bb_width: float) -> str:
        """2. Market Regime Detection"""
        if adx >= 25 and bb_width > 0.02:
            return "TRENDING"
        elif adx < 20 and bb_width < 0.015:
            return "SIDEWAYS"
        return "NORMAL"

    def check_mtf_confluence(self, tf_1m: str, tf_5m: str, tf_15m: str) -> bool:
        """3. Multi-Timeframe Confluence (All 3 must align)"""
        signals = [tf_1m.upper(), tf_5m.upper(), tf_15m.upper()]
        return all(s == "BUY" for s in signals) or all(s == "SELL" for s in signals)

    def calculate_position_size(self, balance: float, base_risk_pct: float = 0.02, atr_pct: float = 0.01) -> float:
        """4. Dynamic Risk & Position Sizing using Win Rate + Volatility"""
        win_rate = self.memory.get_win_rate(window=20)
        confidence_mult = 0.5 + win_rate  # 0.5x to 1.5x
        vol_adj = 1.0 / max(atr_pct * 100, 0.5)
        risk_amount = balance * base_risk_pct * confidence_mult * min(vol_adj, 1.5)
        return round(max(risk_amount, 0.0), 4)

    def get_dashboard_stats(self) -> Dict[str, Any]:
        """5. Data for Dashboard API"""
        return {
            "agent": self.agent_name,
            "win_rate_last_20": round(self.memory.get_win_rate(20) * 100, 2),
            "recent_lessons": self.memory.get_recent_lessons(10)
        }

if __name__ == "__main__":
    engine = StarkOmegaEngine()
    print("[TEST] Regime:", engine.detect_market_regime(adx=28, bb_width=0.03))
    print("[TEST] MTF Confluence:", engine.check_mtf_confluence("BUY", "BUY", "BUY"))
    print("[TEST] Position Size (1000$ bal):", engine.calculate_position_size(1000.0))
