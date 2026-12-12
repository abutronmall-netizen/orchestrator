"""
Base allocation rules — core risk limits and portfolio heat constraints.

Governs risk: defines base risk per trade and enforces max portfolio heat.
Does not generate signals; constrains allocation only.
"""

from __future__ import annotations

from typing import Any


def apply_base_rules(
    state: dict[str, Any],
    config: dict[str, Any],
) -> tuple[float, float, str]:
    """
    Apply base risk rules: define base risk per trade, enforce max portfolio heat.

    Intent: Cap risk when portfolio is already near or at heat limit, preventing
    over-concentration. Conservative: when at limit, denies new risk. Auditable:
    explicit thresholds from config; no randomness.

    Args:
        state: Current allocation state with portfolio_metrics (or inputs).
        config: base_risk_per_trade, max_portfolio_heat, heat_near_limit_threshold.

    Returns:
        (base_risk, multiplier, reason)
        base_risk: Base risk per trade from config (0 if heat at limit).
        multiplier: 0 if heat >= max; scaled 0–1 when near limit; 1.0 otherwise.
        reason: Human-readable explanation.
    """
    base_risk = float(config["base_risk_per_trade"])
    max_heat = float(config["max_portfolio_heat"])
    near_limit_threshold = float(config["heat_near_limit_threshold"])

    portfolio_metrics = state.get("portfolio_metrics", {})
    current_heat = float(portfolio_metrics.get("portfolio_heat", 0))

    # At or above limit: deny new risk (fail closed)
    if current_heat >= max_heat:
        return 0.0, 0.0, "Portfolio heat at or above limit; no new risk allowed."

    # Near limit: scale down risk proportionally
    heat_floor = max_heat * near_limit_threshold
    heat_range = max_heat - heat_floor
    if heat_range > 0 and current_heat > heat_floor:
        headroom = 1.0 - (current_heat - heat_floor) / heat_range
        multiplier = max(0.0, min(1.0, headroom))
        return base_risk, multiplier, (
            f"Portfolio heat near limit ({current_heat:.1%}); risk scaled down."
        )

    # Within limits: full allocation
    return base_risk, 1.0, "Base risk and portfolio heat within limits."
