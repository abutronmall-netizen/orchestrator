"""
Drawdown controls — reduce or halt risk when drawdown thresholds are breached.

Governs risk: denies new risk when drawdown exceeds critical or hard-stop.
Does not generate signals. Conservative: hard stop enforced.
"""

from __future__ import annotations

from typing import Any


def apply_drawdown_controls(
    state: dict[str, Any],
    config: dict[str, Any],
) -> tuple[float, str, str]:
    """
    Reduce or halt risk when drawdown thresholds are breached.

    Intent: Fail closed by denying new risk when drawdown exceeds critical or
    hard-stop levels. Conservative: hard stop is absolute. Auditable: all
    thresholds from config; explicit rule order.

    Args:
        state: Current state with portfolio_metrics (drawdown).
        config: drawdown_thresholds (warning, critical, hard_stop, reduced_multiplier).

    Returns:
        (multiplier, risk_mode, reason)
        multiplier: 0 = halt/emergency, reduced_mult = reduced, 1.0 = normal.
        risk_mode: normal | reduced | halt | emergency.
        reason: Human-readable explanation.
    """
    thresholds = config["drawdown_thresholds"]
    warning = float(thresholds["warning"])
    critical = float(thresholds["critical"])
    hard_stop = float(thresholds["hard_stop"])
    reduced_mult = float(thresholds["reduced_multiplier"])

    portfolio_metrics = state.get("portfolio_metrics", {})
    drawdown = float(portfolio_metrics.get("drawdown", 0))

    # Hard stop: absolute denial of new risk
    if drawdown >= hard_stop:
        return 0.0, "emergency", (
            f"Drawdown {drawdown:.1%} at hard-stop ({hard_stop:.1%}); "
            "all new risk halted."
        )

    # Critical: halt until drawdown improves
    if drawdown >= critical:
        return 0.0, "halt", (
            f"Drawdown {drawdown:.1%} at critical threshold ({critical:.1%}); "
            "no new risk until drawdown improves."
        )

    # Warning: reduce risk
    if drawdown >= warning:
        return reduced_mult, "reduced", (
            f"Drawdown {drawdown:.1%} at warning ({warning:.1%}); "
            f"risk reduced to {reduced_mult:.0%}."
        )

    # Within limits: full allocation
    return 1.0, "normal", f"Drawdown {drawdown:.1%} within limits; full allocation."
