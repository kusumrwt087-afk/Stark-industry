import pytest

from stark_omega_engine import StarkOmegaEngine, StarkOmegaMemory


def test_omega_memory_orders_and_returns_recent_reflections(tmp_path):
    memory = StarkOmegaMemory(str(tmp_path / "omega.db"))
    memory.store_reflection("ctx one", "BUY", "positive", 1.0, "lesson one")
    memory.store_reflection("ctx two", "HOLD", "neutral", 0.0, "lesson two")
    recent = memory.get_recent_lessons(2)
    assert [item["context"] for item in recent] == ["ctx two", "ctx one"]
    assert memory.get_win_rate(2) == pytest.approx(0.5)


def test_omega_memory_validates_limit_and_non_finite_score(tmp_path):
    memory = StarkOmegaMemory(str(tmp_path / "omega.db"))
    with pytest.raises(ValueError):
        memory.get_recent_lessons(0)
    with pytest.raises(ValueError, match="finite"):
        memory.store_reflection("ctx", "BUY", "outcome", float("nan"), "lesson")


def test_omega_engine_bounds_virtual_sizing_and_checks_inputs(tmp_path):
    engine = StarkOmegaEngine(db_path=str(tmp_path / "omega.db"))
    assert 0 <= engine.calculate_position_size(1000) <= 1000
    with pytest.raises(ValueError):
        engine.calculate_position_size(1000, base_risk_pct=2)
    with pytest.raises(ValueError):
        engine.detect_market_regime(float("inf"), 0.02)
    assert engine.check_mtf_confluence("BUY", "BUY", "BUY")
    assert not engine.check_mtf_confluence("BUY", "HOLD", "BUY")
