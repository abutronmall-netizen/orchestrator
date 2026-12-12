"""
Unit tests for Capital Allocation Agent logic.

Uses pytest for test structure.
"""

from __future__ import annotations

import pytest

from agent import CapitalAllocationAgent
from rules.base_rules import apply_base_rules
from rules.regime_adjustments import apply_regime_adjustments
from rules.drawdown_controls import apply_drawdown_controls


def _default_inputs() -> dict:
    return {
        "market_regime": {"regime": "trending", "confidence": 0.85},
        "portfolio_metrics": {
            "current_pnl": 0.0,
            "portfolio_heat": 0.1,
            "drawdown": 0.02,
            "open_positions": 3,
            "total_exposure": 100000.0,
        },
        "execution_discipline_score": 0.9,
    }


class TestCapitalAllocationAgent:
    """Tests for CapitalAllocationAgent orchestration."""

    def test_agent_initializes_with_config_path(self) -> None:
        agent = CapitalAllocationAgent(config_path="config.yaml")
        assert agent._config_path == "config.yaml"
        assert agent._config is not None

    def test_agent_loads_config_json(self) -> None:
        agent = CapitalAllocationAgent(config_path="config.json")
        assert "base_risk_per_trade" in agent._config
        assert "regime_multipliers" in agent._config

    def test_load_inputs_validates_required_fields(self) -> None:
        agent = CapitalAllocationAgent(config_path="config.json")
        with pytest.raises(ValueError, match="Missing required field"):
            agent.load_inputs({"market_regime": {}})

    def test_load_inputs_validates_regime_enum(self) -> None:
        agent = CapitalAllocationAgent(config_path="config.json")
        with pytest.raises(ValueError, match="regime"):
            agent.load_inputs({
                "market_regime": {"regime": "invalid_regime"},
                "portfolio_metrics": {"portfolio_heat": 0.1, "drawdown": 0.05},
                "execution_discipline_score": 0.8,
            })

    def test_load_inputs_accepts_new_regime_values(self) -> None:
        agent = CapitalAllocationAgent(config_path="config.json")
        for regime in ("trend", "range", "chop", "high_vol"):
            agent.load_inputs({
                "market_regime": {"regime": regime, "confidence": 0.8},
                "portfolio_metrics": {"portfolio_heat": 0.1, "drawdown": 0.02},
                "execution_discipline_score": 0.9,
            })
            agent.apply_rules()
            assert agent._allocation_state["regime_multiplier"] >= 0

    def test_load_inputs_validates_execution_score_range(self) -> None:
        agent = CapitalAllocationAgent(config_path="config.json")
        with pytest.raises(ValueError, match="execution_discipline_score"):
            agent.load_inputs({
                "market_regime": {"regime": "trending"},
                "portfolio_metrics": {"portfolio_heat": 0.1, "drawdown": 0.05},
                "execution_discipline_score": 1.5,
            })

    def test_apply_rules_requires_load_inputs_first(self) -> None:
        agent = CapitalAllocationAgent(config_path="config.json")
        with pytest.raises(RuntimeError, match="load_inputs"):
            agent.apply_rules()

    def test_calculate_position_size_requires_apply_rules_first(self) -> None:
        agent = CapitalAllocationAgent(config_path="config.json")
        agent.load_inputs(_default_inputs())
        with pytest.raises(RuntimeError, match="apply_rules"):
            agent.calculate_position_size()

    def test_generate_decision_requires_apply_rules_first(self) -> None:
        agent = CapitalAllocationAgent(config_path="config.json")
        agent.load_inputs(_default_inputs())
        with pytest.raises(RuntimeError, match="apply_rules"):
            agent.generate_decision()

    def test_full_pipeline_normal_allocation(self) -> None:
        agent = CapitalAllocationAgent(config_path="config.json")
        agent.load_inputs(_default_inputs())
        agent.apply_rules()
        decision = agent.generate_decision()
        assert "risk_mode" in decision
        assert "max_risk_per_trade" in decision
        assert "position_size_multiplier" in decision
        assert "allow_trade" in decision
        assert "reason" in decision
        assert decision["risk_mode"] in ("normal", "reduced", "halt", "emergency")
        assert 0 <= decision["position_size_multiplier"] <= 1
        assert isinstance(decision["allow_trade"], bool)
        assert len(decision["reason"]) > 0

    def test_allowed_risk_formula(self) -> None:
        agent = CapitalAllocationAgent(config_path="config.json")
        agent.load_inputs(_default_inputs())
        agent.apply_rules()
        size = agent.calculate_position_size()
        assert size >= 0
        assert size <= agent._config["base_risk_per_trade"]

    def test_volatile_regime_reduces_allocation(self) -> None:
        normal_inputs = _default_inputs()
        volatile_inputs = {**normal_inputs, "market_regime": {"regime": "volatile", "confidence": 0.8}}
        agent = CapitalAllocationAgent(config_path="config.json")
        agent.load_inputs(normal_inputs)
        agent.apply_rules()
        normal_size = agent.calculate_position_size()
        agent.load_inputs(volatile_inputs)
        agent.apply_rules()
        volatile_size = agent.calculate_position_size()
        assert volatile_size < normal_size

    def test_high_drawdown_halts_trading(self) -> None:
        agent = CapitalAllocationAgent(config_path="config.json")
        inputs = _default_inputs()
        inputs["portfolio_metrics"]["drawdown"] = 0.12  # above critical
        agent.load_inputs(inputs)
        agent.apply_rules()
        decision = agent.generate_decision()
        assert decision["risk_mode"] in ("halt", "emergency")
        assert decision["allow_trade"] is False

    def test_low_execution_score_denies_trade(self) -> None:
        agent = CapitalAllocationAgent(config_path="config.json")
        inputs = _default_inputs()
        inputs["execution_discipline_score"] = 0.4  # below min 0.6
        agent.load_inputs(inputs)
        agent.apply_rules()
        decision = agent.generate_decision()
        assert decision["allow_trade"] is False

    def test_decide_fail_closed_on_invalid_inputs(self) -> None:
        """Fail closed: invalid inputs return deny decision, never raise."""
        agent = CapitalAllocationAgent(config_path="config.json")
        decision = agent.decide({"invalid": "inputs"})
        assert decision["allow_trade"] is False
        assert decision["max_risk_per_trade"] == 0.0
        assert decision["position_size_multiplier"] == 0.0
        assert decision["risk_mode"] == "emergency"
        assert "Fail closed" in decision["reason"]

    def test_decide_returns_allow_on_valid_inputs(self) -> None:
        """decide() with valid inputs produces normal decision."""
        agent = CapitalAllocationAgent(config_path="config.json")
        decision = agent.decide(_default_inputs())
        assert "risk_mode" in decision
        assert "allow_trade" in decision
        assert isinstance(decision["allow_trade"], bool)


class TestBaseRules:
    """Tests for base allocation rules."""

    def _base_config(self) -> dict:
        return {
            "base_risk_per_trade": 0.01,
            "max_portfolio_heat": 0.2,
            "heat_near_limit_threshold": 0.85,
        }

    def test_base_rules_returns_multiplier_and_reason(self) -> None:
        base_risk, mult, reason = apply_base_rules(
            state={"portfolio_metrics": {"portfolio_heat": 0.1}},
            config=self._base_config(),
        )
        assert base_risk == 0.01
        assert mult == 1.0
        assert isinstance(reason, str)
        assert len(reason) > 0

    def test_base_rules_zero_when_heat_at_limit(self) -> None:
        base_risk, mult, reason = apply_base_rules(
            state={"portfolio_metrics": {"portfolio_heat": 0.25}},
            config=self._base_config(),
        )
        assert base_risk == 0.0
        assert mult == 0.0
        assert "limit" in reason.lower()


class TestRegimeAdjustments:
    """Tests for regime adjustments."""

    def _regime_config(self) -> dict:
        return {
            "regime_multipliers": {"trend": 1.1, "range": 0.7, "chop": 0.7, "high_vol": 0.5, "unknown": 0.5},
            "min_confidence_threshold": 0.5,
            "low_confidence_penalty": 0.8,
        }

    def test_regime_returns_multiplier_and_reason(self) -> None:
        mult, reason = apply_regime_adjustments(
            state={"market_regime": {"regime": "trending", "confidence": 0.8}},
            config=self._regime_config(),
        )
        assert mult >= 0
        assert isinstance(reason, str)

    def test_trend_increases_risk(self) -> None:
        mult, _ = apply_regime_adjustments(
            state={"market_regime": {"regime": "trend", "confidence": 0.9}},
            config=self._regime_config(),
        )
        assert mult > 1.0

    def test_high_vol_strong_reduction(self) -> None:
        mult, _ = apply_regime_adjustments(
            state={"market_regime": {"regime": "high_vol", "confidence": 0.8}},
            config=self._regime_config(),
        )
        assert mult < 0.7


class TestDrawdownControls:
    """Tests for drawdown controls."""

    def _drawdown_config(self) -> dict:
        return {
            "drawdown_thresholds": {
                "warning": 0.05,
                "critical": 0.10,
                "hard_stop": 0.15,
                "reduced_multiplier": 0.5,
            },
        }

    def test_drawdown_returns_multiplier_mode_reason(self) -> None:
        mult, mode, reason = apply_drawdown_controls(
            state={"portfolio_metrics": {"drawdown": 0.02}},
            config=self._drawdown_config(),
        )
        assert mult in (0.0, 0.5, 1.0)
        assert mode in ("normal", "reduced", "halt", "emergency")
        assert isinstance(reason, str)

    def test_hard_stop_zero_multiplier(self) -> None:
        mult, mode, reason = apply_drawdown_controls(
            state={"portfolio_metrics": {"drawdown": 0.18}},
            config=self._drawdown_config(),
        )
        assert mult == 0.0
        assert mode == "emergency"
        assert "hard-stop" in reason.lower() or "halted" in reason.lower()


# --- Comprehensive regime, drawdown, and discipline tests ---


class TestRegimeChanges:
    """Comprehensive tests for regime-based allocation changes."""

    def _inputs(self, regime: str, confidence: float = 0.85) -> dict:
        return {
            "market_regime": {"regime": regime, "confidence": confidence},
            "portfolio_metrics": {
                "current_pnl": 0.0,
                "portfolio_heat": 0.1,
                "drawdown": 0.02,
                "open_positions": 3,
                "total_exposure": 100000.0,
            },
            "execution_discipline_score": 0.9,
        }

    def test_trend_regime_increases_allocation_vs_ranging(self) -> None:
        """Trend regime (1.1x) should allow more than ranging (0.7x)."""
        agent = CapitalAllocationAgent(config_path="config.json")
        trend_decision = agent.decide(self._inputs("trend"))
        ranging_decision = agent.decide(self._inputs("ranging"))
        assert trend_decision["max_risk_per_trade"] > ranging_decision["max_risk_per_trade"]
        assert trend_decision["position_size_multiplier"] > ranging_decision["position_size_multiplier"]

    def test_ranging_regime_reduces_allocation_vs_trending(self) -> None:
        """Ranging regime (0.7x) should allow less than trending."""
        agent = CapitalAllocationAgent(config_path="config.json")
        ranging_decision = agent.decide(self._inputs("ranging"))
        trending_decision = agent.decide(self._inputs("trending"))
        assert ranging_decision["max_risk_per_trade"] < trending_decision["max_risk_per_trade"]

    def test_chop_regime_reduces_allocation(self) -> None:
        """Chop regime should reduce allocation."""
        agent = CapitalAllocationAgent(config_path="config.json")
        chop_decision = agent.decide(self._inputs("chop"))
        trending_decision = agent.decide(self._inputs("trending"))
        assert chop_decision["max_risk_per_trade"] < trending_decision["max_risk_per_trade"]

    def test_high_vol_regime_strong_reduction(self) -> None:
        """High_vol regime (0.5x) should strongly reduce allocation."""
        agent = CapitalAllocationAgent(config_path="config.json")
        high_vol_decision = agent.decide(self._inputs("high_vol"))
        ranging_decision = agent.decide(self._inputs("ranging"))
        assert high_vol_decision["max_risk_per_trade"] < ranging_decision["max_risk_per_trade"]

    def test_volatile_alias_maps_to_high_vol(self) -> None:
        """Volatile regime should behave like high_vol."""
        agent = CapitalAllocationAgent(config_path="config.json")
        volatile_decision = agent.decide(self._inputs("volatile"))
        high_vol_decision = agent.decide(self._inputs("high_vol"))
        assert volatile_decision["max_risk_per_trade"] == high_vol_decision["max_risk_per_trade"]

    def test_unknown_regime_conservative(self) -> None:
        """Unknown regime should use conservative multiplier."""
        agent = CapitalAllocationAgent(config_path="config.json")
        unknown_decision = agent.decide(self._inputs("unknown"))
        assert unknown_decision["position_size_multiplier"] <= 0.5

    def test_regime_reason_included_in_decision(self) -> None:
        """Decision reason should reflect regime."""
        agent = CapitalAllocationAgent(config_path="config.json")
        for regime, expected_substr in [
            ("trend", "regime"),
            ("high_vol", "regime"),
            ("unknown", "regime"),
        ]:
            decision = agent.decide(self._inputs(regime))
            assert "regime" in decision["reason"].lower() or expected_substr in decision["reason"].lower()

    def test_low_confidence_reduces_allocation(self) -> None:
        """Confidence below min_confidence_threshold (0.5) applies penalty."""
        config = {
            "regime_multipliers": {"trend": 1.1, "range": 0.7, "chop": 0.7, "high_vol": 0.5, "unknown": 0.5},
            "min_confidence_threshold": 0.5,
            "low_confidence_penalty": 0.8,
        }
        high_conf = apply_regime_adjustments(
            state={"market_regime": {"regime": "trend", "confidence": 0.9}},
            config=config,
        )[0]
        low_conf = apply_regime_adjustments(
            state={"market_regime": {"regime": "trend", "confidence": 0.3}},
            config=config,
        )[0]
        assert low_conf < high_conf


class TestDrawdownHalts:
    """Comprehensive tests for drawdown-based halts and reductions."""

    def _inputs(self, drawdown: float) -> dict:
        return {
            "market_regime": {"regime": "trending", "confidence": 0.85},
            "portfolio_metrics": {
                "current_pnl": 0.0,
                "portfolio_heat": 0.1,
                "drawdown": drawdown,
                "open_positions": 3,
                "total_exposure": 100000.0,
            },
            "execution_discipline_score": 0.9,
        }

    def test_drawdown_below_warning_normal(self) -> None:
        """Drawdown below 5% warning: normal allocation."""
        agent = CapitalAllocationAgent(config_path="config.json")
        decision = agent.decide(self._inputs(0.02))
        assert decision["risk_mode"] == "normal"
        assert decision["allow_trade"] is True
        assert decision["position_size_multiplier"] > 0.5

    def test_drawdown_at_warning_reduced(self) -> None:
        """Drawdown at 5% warning: reduced risk mode, multiplier < normal."""
        agent = CapitalAllocationAgent(config_path="config.json")
        normal_decision = agent.decide(self._inputs(0.02))
        reduced_decision = agent.decide(self._inputs(0.06))
        assert reduced_decision["risk_mode"] == "reduced"
        assert reduced_decision["position_size_multiplier"] < normal_decision["position_size_multiplier"]

    def test_drawdown_between_warning_critical_reduced(self) -> None:
        """Drawdown between warning and critical: reduced."""
        agent = CapitalAllocationAgent(config_path="config.json")
        decision = agent.decide(self._inputs(0.075))
        assert decision["risk_mode"] == "reduced"

    def test_drawdown_at_critical_halt(self) -> None:
        """Drawdown at 10% critical: halt, no new risk."""
        agent = CapitalAllocationAgent(config_path="config.json")
        decision = agent.decide(self._inputs(0.11))
        assert decision["risk_mode"] == "halt"
        assert decision["allow_trade"] is False
        assert decision["max_risk_per_trade"] == 0.0
        assert decision["position_size_multiplier"] == 0.0

    def test_drawdown_between_critical_hard_stop_halt(self) -> None:
        """Drawdown between critical and hard_stop: halt."""
        agent = CapitalAllocationAgent(config_path="config.json")
        decision = agent.decide(self._inputs(0.12))
        assert decision["risk_mode"] == "halt"
        assert decision["allow_trade"] is False

    def test_drawdown_at_hard_stop_emergency(self) -> None:
        """Drawdown at 15% hard_stop: emergency."""
        agent = CapitalAllocationAgent(config_path="config.json")
        decision = agent.decide(self._inputs(0.16))
        assert decision["risk_mode"] == "emergency"
        assert decision["allow_trade"] is False
        assert decision["max_risk_per_trade"] == 0.0

    def test_drawdown_above_hard_stop_emergency(self) -> None:
        """Drawdown above hard_stop: emergency."""
        agent = CapitalAllocationAgent(config_path="config.json")
        decision = agent.decide(self._inputs(0.25))
        assert decision["risk_mode"] == "emergency"
        assert decision["allow_trade"] is False

    def test_drawdown_reason_mentions_threshold(self) -> None:
        """Reason string should mention drawdown or threshold."""
        agent = CapitalAllocationAgent(config_path="config.json")
        decision = agent.decide(self._inputs(0.16))
        assert "drawdown" in decision["reason"].lower() or "hard" in decision["reason"].lower()


class TestDisciplinePenalties:
    """Comprehensive tests for execution discipline penalties."""

    def _inputs(self, execution_score: float) -> dict:
        return {
            "market_regime": {"regime": "trending", "confidence": 0.85},
            "portfolio_metrics": {
                "current_pnl": 0.0,
                "portfolio_heat": 0.1,
                "drawdown": 0.02,
                "open_positions": 3,
                "total_exposure": 100000.0,
            },
            "execution_discipline_score": execution_score,
        }

    def test_discipline_below_min_denies_trade(self) -> None:
        """Score below min_execution_score (0.6): deny trade."""
        agent = CapitalAllocationAgent(config_path="config.json")
        for score in (0.0, 0.3, 0.5, 0.59):
            decision = agent.decide(self._inputs(score))
            assert decision["allow_trade"] is False
            assert decision["max_risk_per_trade"] == 0.0

    def test_discipline_at_min_boundary(self) -> None:
        """Score at min (0.6): formula gives 0, so deny trade."""
        agent = CapitalAllocationAgent(config_path="config.json")
        decision = agent.decide(self._inputs(0.6))
        # Exactly at min: (0.6 - 0.6) / (1 - 0.6) = 0 -> discipline_multiplier = 0
        assert decision["allow_trade"] is False

    def test_discipline_above_min_increases_allocation(self) -> None:
        """Higher discipline score increases allocation."""
        agent = CapitalAllocationAgent(config_path="config.json")
        low_decision = agent.decide(self._inputs(0.7))
        high_decision = agent.decide(self._inputs(0.95))
        assert high_decision["max_risk_per_trade"] >= low_decision["max_risk_per_trade"]
        assert high_decision["position_size_multiplier"] >= low_decision["position_size_multiplier"]

    def test_discipline_perfect_score_max_allocation(self) -> None:
        """Score 1.0: maximum discipline multiplier."""
        agent = CapitalAllocationAgent(config_path="config.json")
        agent.load_inputs(self._inputs(1.0))
        agent.apply_rules()
        assert agent._allocation_state["discipline_multiplier"] == 1.0

    def test_discipline_reason_when_below_min(self) -> None:
        """Reason should mention discipline when below min."""
        agent = CapitalAllocationAgent(config_path="config.json")
        decision = agent.decide(self._inputs(0.4))
        assert "discipline" in decision["reason"].lower() or "halted" in decision["reason"].lower()

    def test_discipline_combined_with_drawdown(self) -> None:
        """Discipline penalty and drawdown halt combine: deny."""
        agent = CapitalAllocationAgent(config_path="config.json")
        inputs = {
            "market_regime": {"regime": "trending", "confidence": 0.85},
            "portfolio_metrics": {
                "current_pnl": 0.0,
                "portfolio_heat": 0.1,
                "drawdown": 0.16,
                "open_positions": 3,
                "total_exposure": 100000.0,
            },
            "execution_discipline_score": 0.4,
        }
        decision = agent.decide(inputs)
        assert decision["allow_trade"] is False
        assert decision["risk_mode"] in ("halt", "emergency")
