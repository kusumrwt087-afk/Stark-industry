import math
import sqlite3

import pytest

from stark_omega_engine import StarkOmegaEngine, StarkOmegaMemory


def test_reflection_memory_persists_and_reports_reflection_rate(tmp_path):
    memory = StarkOmegaMemory(str(tmp_path / "omega.db"))
    memory.store_reflection("trend context", "hold", "avoided noisy entry", 1.0, "Wait for confirmation")
    memory.store_reflection("range context", "buy", "false breakout", -0.5, "Avoid weak breakout")
    assert memory.get_positive_reflection_rate() == 0.5
    assert memory.get_win_rate() == 0.5
    assert memory.get_recent_lessons(1)[0]["action"] == "buy"


@pytest.mark.parametrize("score", [float("nan"), float("inf"), -float("inf"), 1.1, -1.1])
def test_memory_rejects_invalid_reward_scores(tmp_path, score):
    memory = StarkOmegaMemory(str(tmp_path / "omega.db"))
    with pytest.raises(ValueError):
        memory.store_reflection("context", "action", "outcome", score, "lesson")


@pytest.mark.parametrize("limit", [0, -1, 1001, True, 1.5])
def test_memory_rejects_invalid_query_limits(tmp_path, limit):
    memory = StarkOmegaMemory(str(tmp_path / "omega.db"))
    with pytest.raises(ValueError):
        memory.get_recent_lessons(limit)


def test_mtf_confluence_handles_missing_or_invalid_values(tmp_path):
    engine = StarkOmegaEngine(db_path=str(tmp_path / "omega.db"))
    assert engine.check_mtf_confluence("buy", "BUY", "buy")
    assert not engine.check_mtf_confluence("BUY", None, "BUY")
    assert not engine.check_mtf_confluence("BUY", "SELL", "BUY")


@pytest.mark.parametrize(
    "balance,risk,atr",
    [
        (-1, 0.02, 0.01),
        (1000, 0, 0.01),
        (1000, 0.06, 0.01),
        (1000, 0.02, 0),
        (1000, 0.02, float("nan")),
    ],
)
def test_virtual_risk_budget_rejects_invalid_inputs(tmp_path, balance, risk, atr):
    engine = StarkOmegaEngine(db_path=str(tmp_path / "omega.db"))
    with pytest.raises(ValueError):
        engine.calculate_position_size(balance, risk, atr)


def test_virtual_risk_budget_is_capped_and_finite(tmp_path):
    engine = StarkOmegaEngine(db_path=str(tmp_path / "omega.db"))
    amount = engine.calculate_position_size(1000, base_risk_pct=0.05, atr_pct=0.001)
    assert math.isfinite(amount)
    assert 0 <= amount <= 50



def test_omega_memory_closes_every_sqlite_connection(tmp_path, monkeypatch):
    memory = StarkOmegaMemory(str(tmp_path / "omega.db"))
    real_connect = sqlite3.connect
    opened = []

    class TrackingConnection:
        def __init__(self, connection):
            self.connection = connection
            self.was_closed = False

        def execute(self, *args, **kwargs):
            return self.connection.execute(*args, **kwargs)

        def commit(self):
            return self.connection.commit()

        def rollback(self):
            return self.connection.rollback()

        def close(self):
            self.was_closed = True
            return self.connection.close()

    def tracked_connect():
        connection = TrackingConnection(real_connect(memory.db_path, timeout=10))
        opened.append(connection)
        return connection

    monkeypatch.setattr(memory, "_connect", tracked_connect)
    memory.store_reflection("context", "action", "outcome", 1.0, "lesson")
    memory.get_recent_lessons()

    assert len(opened) == 2
    assert all(connection.was_closed for connection in opened)
