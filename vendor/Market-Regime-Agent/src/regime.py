from typing import List, Tuple
import numpy as np
import pandas as pd

from .config import RegimeConfig
from .schemas import SignalSnapshot, RegimeDecision
from .indicators import (
    ensure_datetime_index,
    realized_vol_annual,
    trend_strength,
    breadth_pct_above_ma50,
    risk_on_off_score
)

def compute_signals(prices_wide: pd.DataFrame, cfg: RegimeConfig) -> SignalSnapshot:
    df = ensure_datetime_index(prices_wide)
    asof = df.index[-1].date().isoformat()

    # core series
    spy = df["SPY"] if "SPY" in df.columns else df.iloc[:, 0]
    tlt = df["TLT"] if "TLT" in df.columns else None

    ts = trend_strength(spy, cfg.ma_fast, cfg.ma_slow)
    trend = "Up" if (not np.isnan(ts) and ts >= cfg.trend_strong_z) else "Down"

    rv = realized_vol_annual(spy, cfg.vol_window)

    breadth = breadth_pct_above_ma50(df.reset_index(), cfg.ma_fast)

    ro_score = float("nan")
    ro_label = "Unknown"
    if tlt is not None:
        ro_score = risk_on_off_score(spy, tlt, cfg.vol_window)
        ro_label = "Risk-On" if (not np.isnan(ro_score) and ro_score >= cfg.riskoff_edge) else "Risk-Off"

    return SignalSnapshot(
        asof=asof,
        trend=trend,
        trend_strength=float(ts) if not np.isnan(ts) else float("nan"),
        realized_vol_annual=float(rv) if not np.isnan(rv) else float("nan"),
        breadth_pct_above_ma50=float(breadth) if not np.isnan(breadth) else float("nan"),
        risk_on_off=ro_label,
        risk_on_off_score=ro_score
    )

def classify_regime(sig: SignalSnapshot, cfg: RegimeConfig) -> Tuple[str, float, List[str], List[str]]:
    drivers: List[str] = []
    implications: List[str] = []

    # bucket vol
    vol_bucket = "High Vol" if (not np.isnan(sig.realized_vol_annual) and sig.realized_vol_annual >= cfg.vol_high_annual) else "Low/Normal Vol"
    if vol_bucket == "High Vol":
        drivers.append(f"Realized vol ~ {sig.realized_vol_annual:.2f} (≥ {cfg.vol_high_annual:.2f})")
        implications += ["Reduce position size", "Widen or tighten stops intentionally (avoid random)", "Expect larger ranges and slippage"]
    else:
        drivers.append(f"Realized vol ~ {sig.realized_vol_annual:.2f} (< {cfg.vol_high_annual:.2f})")
        implications += ["Position sizing can be normal", "Mean reversion may work better in ranges", "Don’t over-tighten stops"]

    # trend
    if sig.trend == "Up":
        drivers.append(f"MA spread positive (trend_strength ~ {sig.trend_strength:.3f})")
        implications += ["Trend-following setups favored", "Let winners run (with rules)"]
    else:
        drivers.append(f"MA spread non-positive (trend_strength ~ {sig.trend_strength:.3f})")
        implications += ["Favor defense, avoid chasing breakouts", "Consider quicker profit-taking"]

    # breadth
    breadth_bucket = "Weak Breadth" if (not np.isnan(sig.breadth_pct_above_ma50) and sig.breadth_pct_above_ma50 <= cfg.breadth_weak) else "Healthy Breadth"
    if breadth_bucket == "Weak Breadth":
        drivers.append(f"Breadth weak (% above MA50 ~ {sig.breadth_pct_above_ma50:.0%} ≤ {cfg.breadth_weak:.0%})")
        implications += ["Be selective: fewer names are working", "Avoid broad ‘everything rallies’ assumptions"]
    else:
        drivers.append(f"Breadth healthy (% above MA50 ~ {sig.breadth_pct_above_ma50:.0%})")
        implications += ["Broader participation supports trends", "Dip-buying can work (with risk limits)"]

    # risk on/off
    if sig.risk_on_off in ("Risk-On", "Risk-Off"):
        drivers.append(f"{sig.risk_on_off} proxy (SPY/TLT momentum ~ {sig.risk_on_off_score:.4f})")
        if sig.risk_on_off == "Risk-Off":
            implications += ["Prioritize capital preservation", "Avoid high-beta names", "Keep exposure lower"]
        else:
            implications += ["Risk appetite supportive", "Breakouts have better odds", "Rotation opportunities increase"]

    label = f"{sig.risk_on_off} / {vol_bucket} / {('Uptrend' if sig.trend=='Up' else 'Downtrend')} / {breadth_bucket}"

    # simple confidence heuristic (v1)
    score = 0.0
    score += 0.25 if (sig.risk_on_off in ("Risk-On", "Risk-Off")) else 0.0
    score += 0.25 if not np.isnan(sig.realized_vol_annual) else 0.0
    score += 0.25 if not np.isnan(sig.trend_strength) else 0.0
    score += 0.25 if not np.isnan(sig.breadth_pct_above_ma50) else 0.0
    confidence = float(score)

    # de-dupe implications
    implications = list(dict.fromkeys(implications))

    return label, confidence, drivers, implications

def decide(prices_wide: pd.DataFrame, cfg: RegimeConfig) -> RegimeDecision:
    sig = compute_signals(prices_wide, cfg)
    label, confidence, drivers, implications = classify_regime(sig, cfg)
    return RegimeDecision(
        asof=sig.asof,
        label=label,
        confidence=confidence,
        drivers=drivers,
        implications=implications,
        signals=sig
    )
