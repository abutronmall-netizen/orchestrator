"""
Orchestration example — Capital Allocation Agent consuming outputs from upstream agents.

Demonstrates how this agent consumes outputs from:
  - Market-Regime-Agent (regime classification)
  - Portfolio-Analyst-Agent (portfolio metrics)
  - Execution-Discipline-Agent (execution score; optional mock)

Run from project root:
  python examples/orchestration_example.py

Or with Market Regime / Portfolio Analyst installed alongside:
  See ADAPTER NOTES below for integration with real agents.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent import CapitalAllocationAgent


# --- Upstream output structures (match Market-Regime-Agent, Portfolio-Analyst-Agent) ---

# Market Regime Agent output: RegimeDecision (from Market-Regime-Agent/src/schemas.py)
#   - asof: str
#   - label: str  (e.g. "Risk-Off / High Vol / Downtrend / Weak Breadth")
#   - confidence: float  (0..1)
#   - drivers: List[str]
#   - implications: List[str]
#   - signals: SignalSnapshot

# Portfolio Analyst Agent output: compute_portfolio() returns:
#   - total_value: float
#   - holdings: DataFrame (symbol, shares, weight, market_value, ...)
#   - vol_annual: float
#   - ret_total: float
#   Plus derived metrics for Capital Allocation: portfolio_heat, drawdown, total_exposure


def _map_regime_label_to_capital_allocation(label: str) -> str:
    """
    Map Market Regime Agent label to Capital Allocation Agent regime key.

    Label format: "Risk-On/Off / High Vol|Low Vol / Uptrend|Downtrend / Healthy|Weak Breadth"
    Maps to: trend, trending, range, ranging, chop, high_vol, volatile, unknown
    """
    label_upper = label.upper()
    if "HIGH VOL" in label_upper:
        return "high_vol"
    if "LOW VOL" in label_upper or "NORMAL VOL" in label_upper:
        if "UPTREND" in label_upper or "DOWNTREND" in label_upper:
            return "trending" if "UPTREND" in label_upper else "ranging"
        if "WEAK BREADTH" in label_upper:
            return "chop"
        return "trending"
    if "CHOP" in label_upper or "RANGING" in label_upper:
        return "ranging"
    return "unknown"


def adapt_market_regime_output(regime_decision: dict[str, Any]) -> dict[str, Any]:
    """
    Adapt Market Regime Agent output to Capital Allocation Agent market_regime input.

    Args:
        regime_decision: Output from MarketRegimeAgent.run() -> RegimeDecision (as dict).
            Expected keys: label, confidence; may include drivers, implications, signals.

    Returns:
        market_regime dict for Capital Allocation Agent inputs.
    """
    label = regime_decision.get("label", "Unknown")
    confidence = float(regime_decision.get("confidence", 0.5))
    regime_key = _map_regime_label_to_capital_allocation(label)
    return {
        "regime": regime_key,
        "confidence": confidence,
    }


def adapt_portfolio_analyst_output(
    portfolio_result: dict[str, Any],
    peak_equity: float | None = None,
) -> dict[str, Any]:
    """
    Adapt Portfolio Analyst Agent output to Capital Allocation Agent portfolio_metrics input.

    Args:
        portfolio_result: Output from compute_portfolio() or equivalent.
            Expected keys: total_value, holdings (or open_positions), vol_annual;
            optional: ret_total for current_pnl approximation.
        peak_equity: Peak equity for drawdown. If None, assumes no drawdown.

    Returns:
        portfolio_metrics dict for Capital Allocation Agent inputs.
    """
    total_value = float(portfolio_result.get("total_value", 0.0))
    holdings = portfolio_result.get("holdings")
    open_positions = len(holdings) if holdings is not None else int(portfolio_result.get("open_positions", 0))
    vol_annual = float(portfolio_result.get("vol_annual", 0.0))

    # portfolio_heat: aggregate risk as fraction of capital.
    # Use if Portfolio Analyst provides; else proxy from vol_annual.
    portfolio_heat = portfolio_result.get("portfolio_heat")
    if portfolio_heat is None:
        portfolio_heat = min(1.0, vol_annual * 0.6) if vol_annual else 0.0
    else:
        portfolio_heat = float(portfolio_heat)

    # drawdown: (peak - current) / peak
    if peak_equity is not None and peak_equity > 0:
        drawdown = max(0.0, (peak_equity - total_value) / peak_equity)
    else:
        drawdown = 0.0

    # total_exposure: gross notional (for multi-asset; here approx = total_value)
    total_exposure = float(portfolio_result.get("total_exposure", total_value))

    # current_pnl: period PnL (from ret_total * total_value if available)
    ret_total = portfolio_result.get("ret_total", 0.0)
    current_pnl = float(ret_total * total_value) if ret_total else 0.0

    return {
        "current_pnl": current_pnl,
        "portfolio_heat": portfolio_heat,
        "drawdown": drawdown,
        "open_positions": open_positions,
        "total_exposure": total_exposure,
    }


def build_capital_allocation_inputs(
    market_regime_output: dict[str, Any],
    portfolio_analyst_output: dict[str, Any],
    execution_discipline_score: float = 0.9,
    peak_equity: float | None = None,
) -> dict[str, Any]:
    """
    Build Capital Allocation Agent inputs from upstream agent outputs.

    Args:
        market_regime_output: Raw output from Market Regime Agent.
        portfolio_analyst_output: Raw output from Portfolio Analyst Agent.
        execution_discipline_score: From Execution Discipline Agent (0..1).
        peak_equity: Peak equity for drawdown calculation.

    Returns:
        Inputs dict for CapitalAllocationAgent.decide().
    """
    market_regime = adapt_market_regime_output(market_regime_output)
    portfolio_metrics = adapt_portfolio_analyst_output(
        portfolio_analyst_output,
        peak_equity=peak_equity,
    )
    return {
        "market_regime": market_regime,
        "portfolio_metrics": portfolio_metrics,
        "execution_discipline_score": execution_discipline_score,
    }


def main() -> None:
    """Run orchestration: upstream outputs -> Capital Allocation Agent -> decision."""

    # --- Mock outputs (simulate Market Regime Agent and Portfolio Analyst Agent) ---
    # In production: call MarketRegimeAgent.run(prices) and compute_portfolio(holdings, prices)
    # then pass their outputs to adapt_market_regime_output / adapt_portfolio_analyst_output

    # Simulated Market Regime Agent output (RegimeDecision as dict)
    market_regime_output = {
        "asof": "2025-01-31",
        "label": "Risk-On / Low Vol / Uptrend / Healthy Breadth",
        "confidence": 0.85,
        "drivers": [
            "MA spread positive (trend_strength ~ 0.12)",
            "Realized vol ~ 0.15 (< 0.25)",
            "Breadth healthy (% above MA50 ~ 72%)",
            "Risk-On proxy (SPY/TLT momentum ~ 0.0234)",
        ],
        "implications": [
            "Trend-following setups favored",
            "Let winners run (with rules)",
        ],
    }

    # Simulated Portfolio Analyst Agent output (compute_portfolio-style)
    portfolio_analyst_output = {
        "total_value": 485000.0,
        "vol_annual": 0.15,
        "ret_total": 0.025,
        "holdings": [
            {"symbol": "AAPL", "shares": 100, "weight": 0.30},
            {"symbol": "NVDA", "shares": 50, "weight": 0.40},
            {"symbol": "SPY", "shares": 80, "weight": 0.30},
        ],
        "open_positions": 3,
        "total_exposure": 485000.0,
        "portfolio_heat": 0.12,  # If Portfolio Analyst provides heat directly, use it
    }

    # Peak equity for drawdown (e.g. from prior high-water mark)
    peak_equity = 500000.0

    # Execution Discipline score (from Execution Discipline Agent)
    execution_score = 0.88

    # --- Orchestration ---

    inputs = build_capital_allocation_inputs(
        market_regime_output=market_regime_output,
        portfolio_analyst_output=portfolio_analyst_output,
        execution_discipline_score=execution_score,
        peak_equity=peak_equity,
    )

    agent = CapitalAllocationAgent(config_path=str(ROOT / "config.yaml"))
    decision = agent.decide(inputs)

    # --- Output ---

    print("=" * 60)
    print("ORCHESTRATION: Upstream Agents -> Capital Allocation Agent")
    print("=" * 60)
    print("\n1. Market Regime Agent output (consumed):")
    print(f"   label: {market_regime_output['label']}")
    print(f"   confidence: {market_regime_output['confidence']}")
    print(f"   -> adapted regime: {inputs['market_regime']['regime']}")

    print("\n2. Portfolio Analyst Agent output (consumed):")
    print(f"   total_value: {portfolio_analyst_output['total_value']:,.0f}")
    print(f"   vol_annual: {portfolio_analyst_output['vol_annual']:.2f}")
    print(f"   drawdown (vs peak {peak_equity:,.0f}): {inputs['portfolio_metrics']['drawdown']:.1%}")

    print("\n3. Capital Allocation Agent decision:")
    for key, value in decision.items():
        print(f"   {key}: {value}")
    print()


if __name__ == "__main__":
    main()
