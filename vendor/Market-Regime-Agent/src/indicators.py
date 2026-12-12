import numpy as np
import pandas as pd

def ensure_datetime_index(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["date"] = pd.to_datetime(out["date"])
    out = out.sort_values("date").set_index("date")
    return out

def returns(prices: pd.Series) -> pd.Series:
    return prices.pct_change().dropna()

def realized_vol_annual(prices: pd.Series, window: int = 20, trading_days: int = 252) -> float:
    r = returns(prices)
    if len(r) < window:
        return float("nan")
    vol = r.tail(window).std() * np.sqrt(trading_days)
    return float(vol)

def ma(series: pd.Series, window: int) -> pd.Series:
    return series.rolling(window).mean()

def trend_strength(prices: pd.Series, fast: int = 50, slow: int = 200) -> float:
    if len(prices) < slow:
        return float("nan")
    ma_fast = ma(prices, fast).iloc[-1]
    ma_slow = ma(prices, slow).iloc[-1]
    if np.isnan(ma_fast) or np.isnan(ma_slow) or ma_slow == 0:
        return float("nan")
    # normalized spread
    return float((ma_fast - ma_slow) / ma_slow)

def breadth_pct_above_ma50(price_df: pd.DataFrame, window: int = 50) -> float:
    # breadth proxy across the available columns (tickers)
    cols = [c for c in price_df.columns if c != "date"]
    df = ensure_datetime_index(price_df.reset_index() if price_df.index.name else price_df)
    if len(df) < window:
        return float("nan")
    last = df.iloc[-1]
    above = 0
    total = 0
    for c in cols:
        s = df[c].dropna()
        if len(s) < window:
            continue
        total += 1
        if s.iloc[-1] > s.rolling(window).mean().iloc[-1]:
            above += 1
    if total == 0:
        return float("nan")
    return float(above / total)

def risk_on_off_score(spy: pd.Series, tlt: pd.Series, window: int = 20) -> float:
    # log ratio momentum of SPY/TLT over window
    s = spy.dropna()
    b = tlt.dropna()
    idx = s.index.intersection(b.index)
    s = s.loc[idx]
    b = b.loc[idx]
    if len(s) < window + 1:
        return float("nan")
    ratio = np.log(s / b)
    return float(ratio.iloc[-1] - ratio.iloc[-(window+1)])
