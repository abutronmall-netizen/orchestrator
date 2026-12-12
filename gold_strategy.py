"""H1 gold RSI-band backtest. Research only: no orders are sent.

Rules (evaluated on bar close, one position at a time):

- RSI is a 32-period Wilder RMA.
- Bollinger bands are a 32-period SMA of that RSI, plus and minus 2 standard
  deviations (population).
- A buy watch starts when RSI crosses above the lower band or crosses under 30.
- A sell watch starts when RSI crosses under the upper band or crosses over 70.
- A watch stays valid for 35 bars including the bar that set it.
- Buy when a buy watch is valid and RSI crosses above the basis or crosses over 25.
- Sell when a sell watch is valid and RSI crosses under the basis or crosses under 75.
- Stop is 1.5 times ATR(14). Take-profit is 3R. Time stop is 48 bars.
- If stop and target are both touched in a bar, the stop is assumed first.
- Entries are allowed only on bars dated 2026-01-01 or later. Earlier bars are warmup.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

RSI_LEN = 32
BB_LEN = 32
BB_MULT = 2.0
ATR_LEN = 14
WATCH_BARS = 35
STOP_ATR = 1.5
TARGET_R = 3.0
TIME_STOP = 48
YEAR_START = pd.Timestamp("2026-01-01", tz="UTC")


def _rma(series: pd.Series, length: int) -> pd.Series:
    return series.ewm(alpha=1.0 / length, adjust=False).mean()


def _rsi(close: pd.Series, length: int = RSI_LEN) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = _rma(gain, length)
    avg_loss = _rma(loss, length)
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    return 100.0 - (100.0 / (1.0 + rs))


def _atr(df: pd.DataFrame, length: int = ATR_LEN) -> pd.Series:
    prev = df["close"].shift(1)
    tr = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - prev).abs(),
            (df["low"] - prev).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return _rma(tr, length)


def _cross_over(left: np.ndarray, right: np.ndarray) -> np.ndarray:
    prev_l = np.roll(left, 1)
    prev_r = np.roll(right, 1)
    out = (prev_l <= prev_r) & (left > right)
    out[0] = False
    return out


def _cross_under(left: np.ndarray, right: np.ndarray) -> np.ndarray:
    prev_l = np.roll(left, 1)
    prev_r = np.roll(right, 1)
    out = (prev_l >= prev_r) & (left < right)
    out[0] = False
    return out


def run_h1_gold_backtest(df: pd.DataFrame) -> dict[str, Any]:
    """Backtest the H1 rules on an OHLC frame with a UTC datetime index."""
    data = df.sort_index().copy()
    if data.index.tz is None:
        data.index = data.index.tz_localize("UTC")
    else:
        data.index = data.index.tz_convert("UTC")

    rsi = _rsi(data["close"])
    basis = rsi.rolling(BB_LEN).mean()
    dev = rsi.rolling(BB_LEN).std(ddof=0)
    upper = basis + BB_MULT * dev
    lower = basis - BB_MULT * dev
    atr = _atr(data)

    rsi_v = rsi.to_numpy(dtype=float)
    basis_v = basis.to_numpy(dtype=float)
    upper_v = upper.to_numpy(dtype=float)
    lower_v = lower.to_numpy(dtype=float)
    atr_v = atr.to_numpy(dtype=float)
    level30 = np.full(len(data), 30.0)
    level70 = np.full(len(data), 70.0)
    level25 = np.full(len(data), 25.0)
    level75 = np.full(len(data), 75.0)

    buy_watch_trig = _cross_over(rsi_v, lower_v) | _cross_under(rsi_v, level30)
    sell_watch_trig = _cross_under(rsi_v, upper_v) | _cross_over(rsi_v, level70)
    buy_entry_trig = _cross_over(rsi_v, basis_v) | _cross_over(rsi_v, level25)
    sell_entry_trig = _cross_under(rsi_v, basis_v) | _cross_under(rsi_v, level75)

    opens = data["open"].to_numpy(dtype=float)
    highs = data["high"].to_numpy(dtype=float)
    lows = data["low"].to_numpy(dtype=float)
    closes = data["close"].to_numpy(dtype=float)
    stamps = data.index

    buy_watch_until = -1
    sell_watch_until = -1
    position = 0  # 1 long, -1 short
    entry = stop = target = risk = 0.0
    entry_i = -1
    entry_time = None
    trades: list[dict[str, Any]] = []

    def _close(i: int, exit_price: float, reason: str) -> None:
        nonlocal position
        move = (exit_price - entry) if position == 1 else (entry - exit_price)
        r_mult = move / risk if risk else 0.0
        trades.append(
            {
                "side": "buy" if position == 1 else "sell",
                "entry_time": _iso(entry_time),
                "exit_time": _iso(stamps[i]),
                "entry": round(float(entry), 4),
                "exit": round(float(exit_price), 4),
                "stop": round(float(stop), 4),
                "target": round(float(target), 4),
                "r": round(float(r_mult), 4),
                "exit_reason": reason,
                "bars_held": int(i - entry_i),
            }
        )
        position = 0

    for i in range(len(data)):
        if not np.isfinite(rsi_v[i]) or not np.isfinite(basis_v[i]) or not np.isfinite(atr_v[i]):
            continue
        in_year = stamps[i] >= YEAR_START

        if position != 0 and i > entry_i:
            bars_held = i - entry_i
            if position == 1:
                if opens[i] <= stop:
                    _close(i, opens[i], "stop")
                elif opens[i] >= target:
                    _close(i, opens[i], "target")
                elif lows[i] <= stop and highs[i] >= target:
                    _close(i, stop, "stop")
                elif lows[i] <= stop:
                    _close(i, stop, "stop")
                elif highs[i] >= target:
                    _close(i, target, "target")
                elif bars_held >= TIME_STOP:
                    _close(i, closes[i], "time")
            else:
                if opens[i] >= stop:
                    _close(i, opens[i], "stop")
                elif opens[i] <= target:
                    _close(i, opens[i], "target")
                elif highs[i] >= stop and lows[i] <= target:
                    _close(i, stop, "stop")
                elif highs[i] >= stop:
                    _close(i, stop, "stop")
                elif lows[i] <= target:
                    _close(i, target, "target")
                elif bars_held >= TIME_STOP:
                    _close(i, closes[i], "time")

        if buy_watch_trig[i]:
            buy_watch_until = i + WATCH_BARS - 1
        if sell_watch_trig[i]:
            sell_watch_until = i + WATCH_BARS - 1

        if position != 0 or not in_year or atr_v[i] <= 0:
            continue
        buy_valid = buy_watch_until >= i and buy_entry_trig[i]
        sell_valid = sell_watch_until >= i and sell_entry_trig[i]
        if buy_valid and sell_valid:
            continue
        if buy_valid:
            position = 1
        elif sell_valid:
            position = -1
        else:
            continue
        entry = float(closes[i])
        risk = STOP_ATR * float(atr_v[i])
        if position == 1:
            stop = entry - risk
            target = entry + TARGET_R * risk
        else:
            stop = entry + risk
            target = entry - TARGET_R * risk
        entry_i = i
        entry_time = stamps[i]

    ytd = data.loc[data.index >= YEAR_START, "close"].dropna()
    if len(ytd) >= 2:
        bh_return = float(ytd.iloc[-1] / ytd.iloc[0] - 1.0)
        running_max = ytd.cummax()
        bh_dd = float((ytd / running_max - 1.0).min())
        bh_first = _iso(ytd.index[0])
        bh_last = _iso(ytd.index[-1])
    else:
        bh_return = None
        bh_dd = None
        bh_first = None
        bh_last = None

    rs = [t["r"] for t in trades]
    equity = []
    total = 0.0
    peak = 0.0
    max_dd = 0.0
    if trades:
        equity.append({"t": trades[0]["entry_time"], "r": 0.0})
    for trade in trades:
        total += trade["r"]
        peak = max(peak, total)
        max_dd = max(max_dd, peak - total)
        equity.append({"t": trade["exit_time"], "r": round(total, 4)})
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r < 0]
    gross_win = float(sum(wins))
    gross_loss = float(abs(sum(losses)))
    profit_factor = None if gross_loss == 0 else round(gross_win / gross_loss, 4)

    return {
        "label": "2026 year-to-date H1 RSI 32 RMA with Bollinger bands (SMA 32, 2 standard deviations)",
        "kind": "backtest",
        "orders_placed": False,
        "trade_count": len(trades),
        "win_rate": round(len(wins) / len(trades), 4) if trades else None,
        "total_r": round(float(sum(rs)), 4) if trades else 0.0,
        "profit_factor": profit_factor,
        "max_drawdown_r": round(float(max_dd), 4),
        "equity_curve": equity,
        "last_20_trades": trades[-20:],
        "buy_and_hold": {
            "return_pct": None if bh_return is None else round(bh_return * 100.0, 4),
            "max_drawdown_pct": None if bh_dd is None else round(bh_dd * 100.0, 4),
            "first_bar": bh_first,
            "last_bar": bh_last,
            "bars": int(len(ytd)),
        },
    }


def _iso(ts) -> str:
    stamp = pd.Timestamp(ts)
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    else:
        stamp = stamp.tz_convert("UTC")
    return stamp.isoformat()
