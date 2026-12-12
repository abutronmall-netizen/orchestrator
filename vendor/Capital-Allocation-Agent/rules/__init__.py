"""
Allocation rules for the Capital Allocation Agent.

Risk governor rules: constrain and gate risk. Do not generate signals.
Modules: base_rules, regime_adjustments, drawdown_controls.
"""

from rules.base_rules import apply_base_rules
from rules.regime_adjustments import apply_regime_adjustments
from rules.drawdown_controls import apply_drawdown_controls

__all__ = [
    "apply_base_rules",
    "apply_regime_adjustments",
    "apply_drawdown_controls",
]
