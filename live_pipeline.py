"""Run regime, risk limits, and the gold dashboard off live bars."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from gold_strategy import run_h1_gold_backtest
from live_data import LiveBars, LiveDataUnavailable, get_many, get_ohlc, wide_closes

MARKET_SYMBOLS = ("US500", "XAUUSD", "EURUSD", "GBPUSD")
GOLD_TIMEFRAMES = ("D1", "H4", "H1", "M15")


def _load_local():
    try:
        from orchestrator.bootstrap import load_local
    except ImportError:
        from bootstrap import load_local
    return load_local


def _regime_frame(bars: LiveBars) -> pd.DataFrame:
    frame = bars.df[["close"]].rename(columns={"close": bars.instrument}).copy()
    out = frame.reset_index()
    out = out.rename(columns={out.columns[0]: "date"})
    out["date"] = pd.to_datetime(out["date"], utc=True).dt.strftime("%Y-%m-%d %H:%M:%S")
    return out


def _run_regime_on(bars: LiveBars, state_dir) -> dict[str, Any]:
    run_mod = _load_local()("run")
    folder = state_dir / f"regime-{bars.instrument}-{bars.timeframe}"
    decision = run_mod.run_regime(_regime_frame(bars), folder)
    decision["data_source"] = bars.source
    decision["last_bar"] = bars.last_bar
    decision["symbol"] = bars.instrument
    decision["timeframe"] = bars.timeframe
    decision["symbol_used"] = bars.symbol_used
    return decision


def gold_regimes(state_dir) -> dict[str, Any]:
    """Regime on live gold for D1, H4, H1, and M15."""
    by_tf = {}
    for tf in GOLD_TIMEFRAMES:
        bars = get_ohlc("XAUUSD", tf)
        by_tf[tf] = _run_regime_on(bars, state_dir)
    primary = by_tf["D1"]
    return {
        **primary,
        "by_timeframe": {
            tf: {
                "label": body.get("label"),
                "confidence": body.get("confidence"),
                "data_source": body.get("data_source"),
                "last_bar": body.get("last_bar"),
                "symbol_used": body.get("symbol_used"),
                "asof": body.get("asof"),
            }
            for tf, body in by_tf.items()
        },
    }


def live_risk_decision(state_dir, config_path, execution_score: float = 0.88, include_guardian: bool = False) -> dict[str, Any]:
    """Regime plus capital-allocation risk limits on the live symbol set."""
    load_local = _load_local()
    bars = get_many(list(MARKET_SYMBOLS), "D1")
    wide = wide_closes(bars)
    run_mod = load_local("run")
    regime = run_mod.run_regime(wide, state_dir / "regime-book-D1")

    closes = wide.drop(columns=["date"])
    rets = closes.pct_change().dropna(how="any").tail(252)
    if rets.empty:
        raise LiveDataUnavailable("Not enough live bars to estimate risk", [b.source for b in bars.values()])
    weights = np.repeat(1.0 / rets.shape[1], rets.shape[1])
    port = pd.Series(rets.to_numpy() @ weights, index=rets.index)
    equity = (1.0 + port).cumprod()
    current = float(equity.iloc[-1])
    peak = float(equity.max())
    vol = float(port.std() * np.sqrt(252)) if len(port) > 2 else 0.0
    total_value = 100_000.0 * current
    peak_equity = 100_000.0 * peak
    portfolio = {
        "total_value": total_value,
        "vol_annual": vol,
        "ret_total": float(current - 1.0),
        "open_positions": int(closes.shape[1]),
        "total_exposure": total_value,
        "portfolio_heat": min(1.0, vol * 0.6) if vol == vol else 0.0,
        "holdings": list(closes.columns),
    }
    inputs = load_local("adapters").build_capital_allocation_inputs(
        market_regime_output=regime,
        portfolio_analyst_output=portfolio,
        execution_discipline_score=execution_score,
        peak_equity=peak_equity,
    )
    decision = run_mod.run_allocation(inputs, config_path)
    sources = [
        {"symbol": name, "data_source": bars[name].source, "last_bar": bars[name].last_bar, "symbol_used": bars[name].symbol_used}
        for name in MARKET_SYMBOLS
        if name in bars
    ]
    result = {
        "regime": regime,
        "portfolio": {
            "total_value": portfolio["total_value"],
            "vol_annual": portfolio["vol_annual"],
            "open_positions": portfolio["open_positions"],
            "portfolio_heat": portfolio["portfolio_heat"],
            "notional_start": 100_000.0,
            "holdings": portfolio["holdings"],
        },
        "decision": decision,
        "execution_discipline_score": execution_score,
        "data_source": "; ".join(f"{row['symbol']}: {row['data_source']}" for row in sources),
        "last_bar": min(row["last_bar"] for row in sources),
        "window": "trailing 252 daily sessions",
        "sources": sources,
        "live_trading": False,
    }
    if include_guardian:
        label = regime.get("label", "Unknown")
        drawdown_pct = (peak_equity - total_value) / peak_equity * 100.0 if peak_equity else 0.0
        result["guardian_guardrails"] = run_mod._run_guardian(
            total_value=total_value,
            drawdown_pct=drawdown_pct,
            regime_label=label,
        )
    return result


def dashboard_payload(state_dir) -> dict[str, Any]:
    """Gold quote, per-timeframe regime, and the 2026 H1 backtest."""
    quote = get_ohlc("XAUUSD", "M15")
    regimes = gold_regimes(state_dir)
    h1 = get_ohlc("XAUUSD", "H1")
    backtest = run_h1_gold_backtest(h1.df)
    backtest["data_source"] = h1.source
    backtest["last_bar"] = h1.last_bar
    backtest["symbol"] = "XAUUSD"
    backtest["timeframe"] = "H1"
    backtest["symbol_used"] = h1.symbol_used
    backtest["disclaimer"] = (
        f"Backtest on {h1.source}. No broker connection and no orders were placed."
    )
    quotes = []
    book = get_many(list(MARKET_SYMBOLS), "D1")
    for name in MARKET_SYMBOLS:
        bars = book[name]
        quotes.append(
            {
                "symbol": name,
                "last": float(bars.df["close"].iloc[-1]),
                "last_bar": bars.last_bar,
                "data_source": bars.source,
                "symbol_used": bars.symbol_used,
            }
        )
    last_close = float(quote.df["close"].iloc[-1])
    return {
        "status": "ok",
        "live_trading": False,
        "orders_placed": False,
        "gold": {
            "symbol": "XAUUSD",
            "price": last_close,
            "last_bar": quote.last_bar,
            "timeframe": quote.timeframe,
            "data_source": quote.source,
            "symbol_used": quote.symbol_used,
        },
        "quotes": quotes,
        "regimes": regimes["by_timeframe"],
        "backtest": backtest,
    }


def render_dashboard(payload: dict[str, Any] | None, error: str | None = None) -> str:
    """Plain HTML dashboard. Numbers are rendered on the server."""
    if error or not payload:
        body = f"<section class='banner'>DATA UNAVAILABLE</section><p>{_esc(error or 'Live sources failed.')}</p>"
    else:
        body = _dashboard_body(payload)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>QuantTradingOS live gold</title>
  <style>
    :root {{ color-scheme: light; }}
    body {{ margin: 0; background: #f6f3ec; color: #1b1914; font-family: "Iowan Old Style", Palatino, Georgia, serif; }}
    main {{ max-width: 68rem; margin: 0 auto; padding: 1.5rem 1rem 3rem; }}
    h1 {{ font-size: 1.7rem; margin: 0 0 0.2rem; }}
    h2 {{ font-size: 1.15rem; margin: 1.6rem 0 0.5rem; }}
    a {{ color: #0c4a3e; }}
    .sub {{ color: #5c564b; margin-top: 0; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(12rem, 1fr)); gap: 0.75rem; }}
    .card {{ background: #fffdf8; border: 1px solid #e2d8c6; border-radius: 12px; padding: 0.85rem 1rem; }}
    .price {{ font-size: 2rem; font-variant-numeric: tabular-nums; margin: 0.15rem 0; }}
    .label {{ font-family: ui-sans-serif, system-ui, sans-serif; font-size: 0.75rem; letter-spacing: 0.04em; text-transform: uppercase; color: #6b6458; }}
    table {{ width: 100%; border-collapse: collapse; font-family: ui-sans-serif, system-ui, sans-serif; font-size: 0.86rem; }}
    th, td {{ text-align: left; padding: 0.35rem 0.4rem; border-bottom: 1px solid #eadfce; vertical-align: top; }}
    .banner {{ background: #7a1f1f; color: #fff8f4; padding: 0.8rem 1rem; border-radius: 10px; font-weight: 700; }}
    .note {{ font-family: ui-sans-serif, system-ui, sans-serif; font-size: 0.92rem; }}
    svg {{ width: 100%; height: auto; background: #fffdf8; border: 1px solid #e2d8c6; border-radius: 12px; }}
  </style>
</head>
<body>
  <main>
    <h1>QuantTradingOS</h1>
    <p class="sub">Live market dashboard. Research backtest only. No broker and no order placement.</p>
    <p class="note"><a href="/docs">API docs</a> · <a href="/health">Health</a> · <a href="/regime">Regime JSON</a> · <a href="/api/dashboard">Dashboard JSON</a></p>
    {body}
  </main>
</body>
</html>
"""


def _dashboard_body(payload: dict[str, Any]) -> str:
    gold = payload["gold"]
    bt = payload["backtest"]
    bh = bt["buy_and_hold"]
    regime_rows = []
    for tf, row in payload["regimes"].items():
        regime_rows.append(
            "<tr>"
            f"<td>{_esc(tf)}</td>"
            f"<td>{_esc(row.get('label'))}</td>"
            f"<td>{_num(row.get('confidence'))}</td>"
            f"<td>{_esc(row.get('last_bar'))}</td>"
            f"<td>{_esc(row.get('data_source'))}</td>"
            "</tr>"
        )
    quote_bits = []
    for quote in payload["quotes"]:
        quote_bits.append(
            "<div class='card'>"
            f"<div class='label'>{_esc(quote['symbol'])}</div>"
            f"<div class='price'>{_num(quote['last'], 4)}</div>"
            f"<div class='note'>{_esc(quote['last_bar'])}<br>{_esc(quote['data_source'])}</div>"
            "</div>"
        )
    trade_rows = []
    for trade in bt["last_20_trades"]:
        trade_rows.append(
            "<tr>"
            f"<td>{_esc(trade['side'])}</td>"
            f"<td>{_esc(trade['entry_time'])}</td>"
            f"<td>{_esc(trade['exit_time'])}</td>"
            f"<td>{trade['entry']}</td>"
            f"<td>{trade['exit']}</td>"
            f"<td>{trade['r']}</td>"
            f"<td>{_esc(trade['exit_reason'])}</td>"
            f"<td>{trade['bars_held']}</td>"
            "</tr>"
        )
    if not trade_rows:
        trade_rows.append("<tr><td colspan='8'>No closed trades in the 2026 window.</td></tr>")
    pf = bt["profit_factor"]
    pf_txt = "n/a (no losing trades)" if pf is None else str(pf)
    win = bt["win_rate"]
    win_txt = "n/a" if win is None else f"{win * 100:.1f}%"
    return f"""
    <section class="card">
      <div class="label">Gold last price ({_esc(gold['timeframe'])})</div>
      <div class="price">{_num(gold['price'], 2)}</div>
      <p class="note">Last bar {_esc(gold['last_bar'])} UTC<br>Source: {_esc(gold['data_source'])}</p>
    </section>
    <h2>Other live marks (daily)</h2>
    <div class="grid">{''.join(quote_bits)}</div>
    <h2>Regime by gold timeframe</h2>
    <p class="note">Each row is the Market-Regime-Agent reading of that gold series. The risk-on/off leg stays Unknown without a bond comparison, so the label starts with Unknown and confidence is 0.75 when trend, volatility, and breadth are defined.</p>
    <div class="card">
      <table>
        <thead><tr><th>Timeframe</th><th>Regime</th><th>Confidence</th><th>Last bar</th><th>Source</th></tr></thead>
        <tbody>{''.join(regime_rows)}</tbody>
      </table>
    </div>
    <h2>2026 year-to-date H1 backtest</h2>
    <p class="note">{_esc(bt['disclaimer'])}</p>
    <div class="grid">
      <div class="card"><div class="label">Trades</div><div class="price">{bt['trade_count']}</div></div>
      <div class="card"><div class="label">Win rate</div><div class="price">{win_txt}</div></div>
      <div class="card"><div class="label">Total R</div><div class="price">{bt['total_r']}</div></div>
      <div class="card"><div class="label">Profit factor</div><div class="price">{pf_txt}</div></div>
      <div class="card"><div class="label">Max drawdown (R)</div><div class="price">{bt['max_drawdown_r']}</div></div>
      <div class="card"><div class="label">Buy and hold</div><div class="price">{_num(bh.get('return_pct'), 2)}%</div><div class="note">Max DD {_num(bh.get('max_drawdown_pct'), 2)}% · {_esc(bh.get('bars'))} H1 bars</div></div>
    </div>
    <h2>Equity curve (cumulative R)</h2>
    {_equity_svg(bt['equity_curve'])}
    <h2>Last 20 trades</h2>
    <div class="card">
      <table>
        <thead><tr><th>Side</th><th>Entry</th><th>Exit</th><th>Entry px</th><th>Exit px</th><th>R</th><th>Exit</th><th>Bars</th></tr></thead>
        <tbody>{''.join(trade_rows)}</tbody>
      </table>
    </div>
    """


def _equity_svg(points: list[dict]) -> str:
    vals = [float(p["r"]) for p in points] or [0.0]
    if len(vals) == 1:
        vals = [0.0, vals[0]]
    lo = min(vals + [0.0])
    hi = max(vals + [0.0])
    span = hi - lo or 1.0
    width, height, pad = 640, 220, 16

    def xy(i: int, value: float) -> str:
        x = pad + (width - 2 * pad) * (i / (len(vals) - 1))
        y = pad + (height - 2 * pad) * (1 - (value - lo) / span)
        return f"{x:.1f},{y:.1f}"

    poly = " ".join(xy(i, v) for i, v in enumerate(vals))
    zero_y = pad + (height - 2 * pad) * (1 - (0 - lo) / span)
    return (
        f"<svg viewBox='0 0 {width} {height}' role='img' aria-label='Cumulative R equity curve'>"
        f"<line x1='{pad}' y1='{zero_y:.1f}' x2='{width - pad}' y2='{zero_y:.1f}' stroke='#c8bba6' />"
        f"<polyline fill='none' stroke='#0c4a3e' stroke-width='2' points='{poly}' />"
        "</svg>"
    )


def _esc(value) -> str:
    text = "" if value is None else str(value)
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _num(value, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return _esc(value)
