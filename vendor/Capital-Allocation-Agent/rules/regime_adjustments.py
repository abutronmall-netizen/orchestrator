"""
Regime adjustments — scale risk parameters by market regime.

Governs risk: adjusts allocation bounds based on regime. Does not generate
signals. Conservative: unknown regime uses lowest multiplier.
"""

from __future__ import annotations

from typing import Any

# Canonical regime keys; aliases map to these for lookup
_REGIME_ALIASES: dict[str, str] = {
    "trend": "trend",
    "trending": "trend",
    "range": "range",
    "ranging": "range",
    "chop": "chop",
    "choppy": "chop",
    "high_vol": "high_vol",
    "volatile": "high_vol",
    "volatility": "high_vol",
    "unknown": "unknown",
}


def apply_regime_adjustments(
    state: dict[str, Any],
    config: dict[str, Any],
) -> tuple[float, str]:
    """
    Adjust risk multiplier based on market regime.

    Intent: Reduce risk in choppy/ranging or high-volatility regimes; allow
    full or increased risk in trending regimes. Conservative: unknown regime
    uses lowest multiplier. Auditable: all values from config.

    Args:
        state: Current state with market_regime (regime, confidence).
        config: regime_multipliers, min_confidence_threshold, low_confidence_penalty.

    Returns:
        (multiplier, reason)
    """
    multipliers = config["regime_multipliers"]
    regime_raw = state.get("market_regime", {}).get("regime", "unknown")
    min_confidence = float(config["min_confidence_threshold"])
    confidence = float(state.get("market_regime", {}).get("confidence", min_confidence))

    regime_normalized = str(regime_raw).lower().replace(" ", "_")
    regime_key = _REGIME_ALIASES.get(regime_normalized, "unknown")

    multiplier = multipliers.get(
        regime_key,
        multipliers.get(regime_raw, multipliers["unknown"]),
    )
    multiplier = float(multiplier)

    if regime_key == "trend":
        reason = f"Trending regime; risk increased ({multiplier:.2f}x)."
    elif regime_key in ("range", "chop"):
        reason = f"Ranging/choppy regime; risk reduced ({multiplier:.2f}x)."
    elif regime_key == "high_vol":
        reason = f"High volatility regime; strong risk reduction ({multiplier:.2f}x)."
    else:
        reason = f"Unknown regime; conservative multiplier ({multiplier:.2f}x)."

    low_confidence_penalty = float(config["low_confidence_penalty"])
    if confidence < min_confidence:
        multiplier *= low_confidence_penalty
        reason += f" Low confidence ({confidence:.0%}) applied {low_confidence_penalty}x penalty."
    return multiplier, reason
