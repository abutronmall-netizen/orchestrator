"""
Capital Allocation Agent — Risk governor for QuantTradingOS.

Governs risk: constrains position sizing, enforces risk limits, and gates
trade eligibility. Does NOT generate trade signals, alpha, or entry/exit
recommendations. Consumes regime, portfolio state, and execution discipline
from upstream agents; produces allow/deny decisions and risk bounds.

Style: institutional, conservative, auditable. Clarity over cleverness.
Engineering: Python 3.10+, no external dependencies, deterministic, fail closed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from rules.base_rules import apply_base_rules
from rules.drawdown_controls import apply_drawdown_controls
from rules.regime_adjustments import apply_regime_adjustments


def _load_config(path: str) -> dict[str, Any]:
    """
    Load config from JSON or YAML (stdlib only; minimal YAML for our format).

    Raises FileNotFoundError if path not found. No external dependencies.
    """
    p = Path(path)
    if not p.exists():
        alt = Path(path).with_suffix(".json" if path.endswith(".yaml") else ".yaml")
        if alt.exists():
            p = alt
        else:
            raise FileNotFoundError(f"Config not found: {path}")

    text = p.read_text()
    if p.suffix in (".json",):
        return json.loads(text)

    # Minimal YAML parser (stdlib only). Parses key: value and nested blocks.
    # Supports: top-level scalars, nested objects. Numeric values auto-converted.
    result: dict[str, Any] = {}
    stack: list[tuple[int, dict[str, Any]]] = [(0, result)]
    for line in text.splitlines():
        line_stripped = line.split("#")[0].rstrip()
        if not line_stripped:
            continue
        indent = len(line) - len(line.lstrip())
        if ":" not in line_stripped:
            continue
        key, _, value = line_stripped.partition(":")
        key = key.strip()
        value = value.strip()
        while len(stack) > 1 and stack[-1][0] >= indent:
            stack.pop()
        parent = stack[-1][1]
        if value:
            try:
                value = float(value)
            except ValueError:
                pass
            parent[key] = value
        else:
            child: dict[str, Any] = {}
            parent[key] = child
            stack.append((indent, child))
    return result


def _validate_inputs(data: dict[str, Any]) -> None:
    """
    Validate inputs against schemas/inputs.json requirements.

    Raises ValueError on failure. Intended to reject invalid inputs before
    any allocation logic runs; callers should treat validation errors as
    deny-risk (fail closed).
    """
    required = ["market_regime", "portfolio_metrics", "execution_discipline_score"]
    for key in required:
        if key not in data:
            raise ValueError(f"Missing required field: {key}")

    mr = data["market_regime"]
    if not isinstance(mr, dict):
        raise ValueError("market_regime must be an object")
    regime = mr.get("regime")
    valid = ("trend", "trending", "range", "ranging", "chop", "choppy", "high_vol", "volatile", "unknown")
    if regime not in valid:
        raise ValueError(f"market_regime.regime must be one of {valid}; got {regime!r}")

    pm = data["portfolio_metrics"]
    if not isinstance(pm, dict):
        raise ValueError("portfolio_metrics must be an object")
    for k, (lo, hi) in [("portfolio_heat", (0, 1)), ("drawdown", (0, 1))]:
        if k in pm:
            v = pm[k]
            if not isinstance(v, (int, float)) or not (lo <= v <= hi):
                raise ValueError(f"portfolio_metrics.{k} must be in [{lo}, {hi}]; got {v}")

    score = data["execution_discipline_score"]
    if not isinstance(score, (int, float)) or not (0 <= score <= 1):
        raise ValueError(f"execution_discipline_score must be in [0, 1]; got {score}")


def _deny_decision(reason: str) -> dict[str, Any]:
    """Return a fail-closed allocation decision: no risk, no trade."""
    return {
        "risk_mode": "emergency",
        "max_risk_per_trade": 0.0,
        "position_size_multiplier": 0.0,
        "allow_trade": False,
        "reason": reason,
    }


class CapitalAllocationAgent:
    """
    Risk governor: constrains allocation; does not generate signals.

    Loads inputs from upstream agents, applies configurable rules, and
    produces structured allow/deny decisions with risk bounds. Conservative:
    when in doubt, denies risk. Auditable: explicit rule order, no randomness.
    """

    def __init__(self, config_path: str = "config.yaml") -> None:
        self._config_path = config_path
        self._config = _load_config(config_path)
        self._inputs: dict[str, Any] | None = None
        self._allocation_state: dict[str, Any] = {}

    def load_inputs(self, inputs: dict[str, Any]) -> None:
        """
        Load and validate inputs from upstream agents.

        Validates against schemas/inputs.json and stores normalized values internally.
        Raises ValueError if inputs are invalid; callers should treat this as deny-risk.
        """
        _validate_inputs(inputs)
        self._inputs = {
            "market_regime": {
                "regime": inputs["market_regime"].get("regime", "unknown"),
                "confidence": float(inputs["market_regime"].get("confidence", self._config["min_confidence_threshold"])),
            },
            "portfolio_metrics": {
                "current_pnl": float(inputs["portfolio_metrics"].get("current_pnl", 0)),
                "portfolio_heat": float(inputs["portfolio_metrics"].get("portfolio_heat", 0)),
                "drawdown": float(inputs["portfolio_metrics"].get("drawdown", 0)),
                "open_positions": int(inputs["portfolio_metrics"].get("open_positions", 0)),
                "total_exposure": float(inputs["portfolio_metrics"].get("total_exposure", 0)),
            },
            "execution_discipline_score": float(inputs["execution_discipline_score"]),
        }

    def apply_rules(self) -> None:
        """
        Apply allocation rules in strict order.

        Intent: Evaluate base risk, regime, drawdown, and discipline in sequence;
        deterministic given inputs and config.
        1. Base risk rules (base risk, max portfolio heat)
        2. Market regime adjustments
        3. Drawdown controls
        4. Execution discipline penalties
        """
        if self._inputs is None:
            raise RuntimeError("load_inputs() must be called before apply_rules()")

        config = self._config
        inputs = self._inputs
        execution_score = inputs["execution_discipline_score"]
        rule_state = {
            "portfolio_metrics": inputs["portfolio_metrics"],
            "market_regime": inputs["market_regime"],
        }

        # Step 1: Base risk rules (define base risk, enforce max heat)
        base_risk, heat_multiplier, _ = apply_base_rules(rule_state, config)

        # Step 2: Regime adjustments (scale by market regime)
        regime_multiplier, _ = apply_regime_adjustments(rule_state, config)

        # Step 3: Drawdown controls (reduce or halt on drawdown breach)
        drawdown_multiplier, risk_mode, _ = apply_drawdown_controls(rule_state, config)

        # Step 4: Execution discipline penalties
        min_execution_score = config["min_execution_score"]
        if execution_score < min_execution_score:
            discipline_multiplier = 0.0
            if risk_mode == "normal":
                risk_mode = "halt"
        else:
            scale = config["execution_score_scale"]
            if min_execution_score >= 1.0:
                discipline_multiplier = scale
            else:
                score_range = 1.0 - min_execution_score
                raw_multiplier = (execution_score - min_execution_score) / score_range * scale
                discipline_multiplier = min(scale, raw_multiplier)

        self._allocation_state = {
            "base_risk": base_risk,
            "heat_multiplier": heat_multiplier,
            "regime_multiplier": regime_multiplier,
            "drawdown_multiplier": drawdown_multiplier,
            "discipline_multiplier": discipline_multiplier,
            "risk_mode": risk_mode,
        }

    def calculate_position_size(
        self,
        base_risk: float | None = None,
        symbol: str | None = None,
    ) -> float:
        """
        Compute allowed risk per trade.

        Formula: base_risk × heat × regime × drawdown × discipline. Clamped
        to config min/max bounds. Deterministic given current allocation state.
        """
        if not self._allocation_state:
            raise RuntimeError("apply_rules() must be called before calculate_position_size()")

        config = self._config
        state = self._allocation_state
        base = base_risk if base_risk is not None else state["base_risk"]

        # Formula: base × heat × regime × drawdown × discipline
        heat_mult = state.get("heat_multiplier", 1.0)
        regime_mult = state["regime_multiplier"]
        drawdown_mult = state["drawdown_multiplier"]
        discipline_mult = state["discipline_multiplier"]
        raw_allowed = base * heat_mult * regime_mult * drawdown_mult * discipline_mult

        # Clamp to config bounds
        min_risk = config["min_risk_per_trade"]
        max_risk = config["max_risk_per_trade"]
        allowed_risk = max(min_risk, min(max_risk, raw_allowed))

        return allowed_risk

    def generate_decision(self) -> dict[str, Any]:
        """
        Return allocation decision matching schemas/outputs.json.

        Produces allow_trade, max_risk_per_trade, position_size_multiplier, risk_mode,
        and a human-readable reason. Deterministic: same internal state yields same output.
        """
        if not self._allocation_state:
            raise RuntimeError("apply_rules() must be called before generate_decision()")

        config = self._config
        state = self._allocation_state

        max_risk_per_trade = self.calculate_position_size()

        # Position size multiplier = product of rule multipliers
        heat_mult = state.get("heat_multiplier", 1.0)
        regime_mult = state["regime_multiplier"]
        drawdown_mult = state["drawdown_multiplier"]
        discipline_mult = state["discipline_multiplier"]
        raw_multiplier = heat_mult * regime_mult * drawdown_mult * discipline_mult

        min_mult = config["min_position_size_multiplier"]
        max_mult = config["max_position_size_multiplier"]
        position_size_multiplier = max(min_mult, min(max_mult, raw_multiplier))

        # Allow trade only if all gates pass
        allow_trade = (
            max_risk_per_trade > 0
            and position_size_multiplier > 0
            and discipline_mult > 0
        )

        # Build human-readable reason for audit trail
        reason_parts = []
        if state["risk_mode"] == "emergency":
            reason_parts.append("Drawdown at hard-stop; no new risk.")
        elif state["risk_mode"] == "halt":
            reason_parts.append(
                "Drawdown critical or execution discipline below minimum; trading halted."
            )
        elif state["risk_mode"] == "reduced":
            reason_parts.append("Drawdown warning; risk reduced.")
        if discipline_mult == 0:
            reason_parts.append("Execution discipline score below minimum.")
        if (
            self._inputs
            and self._inputs["portfolio_metrics"]["portfolio_heat"] >= config["max_portfolio_heat"]
        ):
            reason_parts.append("Portfolio heat at limit.")
        if not reason_parts:
            reason_parts.append(
                f"Within limits: regime={regime_mult:.2f}x, "
                f"position_mult={position_size_multiplier:.2f}, allow_trade={allow_trade}."
            )

        return {
            "risk_mode": state["risk_mode"],
            "max_risk_per_trade": round(max_risk_per_trade, 6),
            "position_size_multiplier": round(position_size_multiplier, 4),
            "allow_trade": allow_trade,
            "reason": " ".join(reason_parts),
        }

    def decide(self, inputs: dict[str, Any]) -> dict[str, Any]:
        """
        Full pipeline: load inputs, apply rules, generate decision.

        Fail closed: on any validation error, config error, or runtime error,
        returns a deny-risk decision (allow_trade=False, max_risk=0) instead
        of raising. Ensures downstream always receives a usable decision.
        """
        try:
            self.load_inputs(inputs)
            self.apply_rules()
            return self.generate_decision()
        except (ValueError, FileNotFoundError, KeyError, TypeError, RuntimeError) as e:
            return _deny_decision(f"Fail closed: {type(e).__name__}: {e}")
