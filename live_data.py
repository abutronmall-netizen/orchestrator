"""Live OHLC from free, keyless HTTPS sources.

Primary source is the Yahoo Finance chart API (query2, then query1). Stooq CSV
is the fallback. Results are cached in memory for 60 seconds.

Gold prefers a spot symbol. If spot is missing, COMEX gold futures (GC=F) are
used and the source string says so. There is no silent sample-file fallback:
if every source fails, LiveDataUnavailable is raised.
"""

from __future__ import annotations

import io
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import httpx
import pandas as pd

CACHE_SECONDS = 60
_CACHE: dict[tuple, tuple[float, "LiveBars"]] = {}
_LOCK = threading.Lock()
_CLIENT: httpx.Client | None = None
_CRUMB: str | None = None

_UA = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json,text/csv,*/*",
}

_YAHOO_HOSTS = (
    "https://query2.finance.yahoo.com",
    "https://query1.finance.yahoo.com",
)

# Spot symbols are tried first. GC=F is the labelled futures fallback.
_GOLD_YAHOO = (
    ("XAUUSD=X", "Yahoo Finance chart XAUUSD=X (spot)"),
    ("XAU=X", "Yahoo Finance chart XAU=X (spot)"),
    ("GC=F", "Yahoo Finance chart GC=F (COMEX gold futures; spot XAUUSD unavailable)"),
)
_GOLD_STOOQ = (
    ("xauusd", "Stooq xauusd (spot)"),
    ("gc.f", "Stooq gc.f (COMEX gold futures; spot XAUUSD unavailable)"),
)

_INSTRUMENTS: dict[str, dict[str, tuple]] = {
    "XAUUSD": {"yahoo": _GOLD_YAHOO, "stooq": _GOLD_STOOQ},
    "EURUSD": {
        "yahoo": (("EURUSD=X", "Yahoo Finance chart EURUSD=X"),),
        "stooq": (("eurusd", "Stooq eurusd"),),
    },
    "GBPUSD": {
        "yahoo": (("GBPUSD=X", "Yahoo Finance chart GBPUSD=X"),),
        "stooq": (("gbpusd", "Stooq gbpusd"),),
    },
    "US500": {
        "yahoo": (
            ("^GSPC", "Yahoo Finance chart ^GSPC (S&P 500 index, US500 proxy)"),
            ("ES=F", "Yahoo Finance chart ES=F (S&P 500 futures; index unavailable)"),
        ),
        "stooq": (
            ("^spx", "Stooq ^spx (S&P 500 index, US500 proxy)"),
            ("us500", "Stooq us500"),
        ),
    },
}

_ALIASES = {
    "GOLD": "XAUUSD",
    "XAU": "XAUUSD",
    "GC=F": "XAUUSD",
    "EURUSD=X": "EURUSD",
    "GBPUSD=X": "GBPUSD",
    "SPX": "US500",
    "^GSPC": "US500",
    "US500": "US500",
    "SPY": "SPY",
}

_TIMEFRAMES = {
    "D1": {"yahoo_interval": "1d", "yahoo_range": "5y", "stooq": "d"},
    "H1": {"yahoo_interval": "1h", "yahoo_range": None, "stooq": "h"},
    "M15": {"yahoo_interval": "15m", "yahoo_range": "60d", "stooq": "15"},
    "H4": {"yahoo_interval": "1h", "yahoo_range": None, "stooq": "h"},
}


class LiveDataUnavailable(Exception):
    """Every live source failed. Callers must not substitute sample prices."""

    def __init__(self, message: str, sources_tried: list[str] | None = None):
        super().__init__(message)
        self.sources_tried = sources_tried or []


@dataclass
class LiveBars:
    instrument: str
    timeframe: str
    source: str
    symbol_used: str
    last_bar: str
    df: pd.DataFrame

    def meta(self) -> dict[str, str]:
        return {
            "instrument": self.instrument,
            "timeframe": self.timeframe,
            "data_source": self.source,
            "symbol_used": self.symbol_used,
            "last_bar": self.last_bar,
        }


def canon_instrument(symbol: str) -> str:
    key = (symbol or "").strip().upper()
    return _ALIASES.get(key, key)


def get_ohlc(symbol: str, timeframe: str) -> LiveBars:
    """Return cached live bars. timeframe is D1, H4, H1, or M15."""
    instrument = canon_instrument(symbol)
    tf = timeframe.upper()
    if tf not in _TIMEFRAMES:
        raise LiveDataUnavailable(f"Unsupported timeframe {timeframe}", [timeframe])
    if tf == "H4":
        base = get_ohlc(instrument, "H1")
        resampled = _resample_h4(base.df)
        if resampled.empty:
            raise LiveDataUnavailable(
                f"H4 resample of {instrument} produced no bars",
                [base.source],
            )
        return LiveBars(
            instrument=instrument,
            timeframe="H4",
            source=f"{base.source}; H4 resampled from H1",
            symbol_used=base.symbol_used,
            last_bar=_last_bar(resampled),
            df=resampled,
        )

    key = (instrument, tf)
    now = time.monotonic()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and now - hit[0] < CACHE_SECONDS:
            return hit[1]
    bars = _fetch(instrument, tf)
    with _LOCK:
        _CACHE[key] = (time.monotonic(), bars)
    return bars


def get_many(symbols: list[str], timeframe: str) -> dict[str, LiveBars]:
    """Fetch several instruments. Parallel across symbols, not across hosts."""
    from concurrent.futures import ThreadPoolExecutor

    names = [canon_instrument(s) for s in symbols]
    out: dict[str, LiveBars] = {}
    errors: list[str] = []
    with ThreadPoolExecutor(max_workers=min(4, len(names))) as pool:
        futs = {pool.submit(get_ohlc, name, timeframe): name for name in names}
        for fut, name in futs.items():
            try:
                out[name] = fut.result()
            except LiveDataUnavailable as exc:
                errors.append(f"{name}: {exc}")
                errors.extend(exc.sources_tried)
    if errors and len(out) != len(names):
        missing = [n for n in names if n not in out]
        raise LiveDataUnavailable(
            "DATA UNAVAILABLE for " + ", ".join(missing),
            errors,
        )
    return out


def wide_closes(bars_by_name: dict[str, LiveBars]) -> pd.DataFrame:
    """Date-indexed wide close table. Timestamps stay full precision (intraday safe)."""
    frames = []
    for name, bars in bars_by_name.items():
        series = bars.df["close"].copy()
        series.index = pd.to_datetime(series.index, utc=True).normalize()
        series = series[~series.index.duplicated(keep="last")]
        frames.append(series.rename(name))
    wide = pd.concat(frames, axis=1).sort_index().dropna(how="any")
    if wide.empty:
        raise LiveDataUnavailable("Aligned live closes are empty", [b.source for b in bars_by_name.values()])
    out = wide.reset_index()
    out = out.rename(columns={out.columns[0]: "date"})
    out["date"] = pd.to_datetime(out["date"], utc=True).dt.strftime("%Y-%m-%d %H:%M:%S")
    return out


def _fetch(instrument: str, timeframe: str) -> LiveBars:
    spec = _TIMEFRAMES[timeframe]
    tried: list[str] = []
    book = _INSTRUMENTS.get(instrument)
    yahoo_candidates: tuple
    stooq_candidates: tuple
    if book:
        yahoo_candidates = book["yahoo"]
        stooq_candidates = book["stooq"]
    else:
        yahoo_candidates = ((instrument, f"Yahoo Finance chart {instrument}"),)
        stooq_candidates = ((instrument.lower(), f"Stooq {instrument.lower()}"),)

    period1 = period2 = None
    if spec["yahoo_range"] is None:
        # H1 history must cover 2026 plus indicator warmup, inside Yahoo's ~730 day window.
        period1 = int(datetime(2025, 10, 1, tzinfo=timezone.utc).timestamp())
        period2 = int(datetime.now(timezone.utc).timestamp()) + 86400

    for yahoo_symbol, label in yahoo_candidates:
        frame, note = _yahoo_chart(
            yahoo_symbol,
            interval=spec["yahoo_interval"],
            range_=spec["yahoo_range"],
            period1=period1,
            period2=period2,
        )
        tried.append(note)
        if frame is not None and not frame.empty:
            return LiveBars(
                instrument=instrument,
                timeframe=timeframe,
                source=label,
                symbol_used=yahoo_symbol,
                last_bar=_last_bar(frame),
                df=frame,
            )

    for stooq_symbol, label in stooq_candidates:
        frame, note = _stooq_chart(stooq_symbol, spec["stooq"])
        tried.append(note)
        if frame is not None and not frame.empty:
            return LiveBars(
                instrument=instrument,
                timeframe=timeframe,
                source=label,
                symbol_used=stooq_symbol,
                last_bar=_last_bar(frame),
                df=frame,
            )

    raise LiveDataUnavailable(
        f"DATA UNAVAILABLE for {instrument} {timeframe}",
        tried,
    )


def _http() -> httpx.Client:
    global _CLIENT
    with _LOCK:
        if _CLIENT is None:
            _CLIENT = httpx.Client(headers=_UA, timeout=20.0, follow_redirects=True)
            try:
                _CLIENT.get("https://fc.yahoo.com")
            except Exception:
                pass
        return _CLIENT


def _crumb() -> str | None:
    global _CRUMB
    if _CRUMB:
        return _CRUMB
    try:
        response = _http().get("https://query2.finance.yahoo.com/v1/test/getcrumb")
    except Exception:
        return None
    text = response.text.strip()
    if response.status_code == 200 and text and "<" not in text and len(text) < 64:
        _CRUMB = text
        return _CRUMB
    return None


def _yahoo_chart(
    symbol: str,
    interval: str,
    range_: str | None,
    period1: int | None,
    period2: int | None,
) -> tuple[pd.DataFrame | None, str]:
    params: dict[str, Any] = {"interval": interval, "includePrePost": "false"}
    if range_:
        params["range"] = range_
    else:
        params["period1"] = period1
        params["period2"] = period2
    path = quote(symbol, safe="")
    notes = []
    client = _http()
    for host in _YAHOO_HOSTS:
        url = f"{host}/v8/finance/chart/{path}"
        try:
            response = client.get(url, params=params)
        except Exception as exc:
            notes.append(f"{host} {symbol}: {exc.__class__.__name__}")
            continue
        if response.status_code in (401, 429):
            crumb = _crumb()
            if crumb:
                retry = dict(params)
                retry["crumb"] = crumb
                try:
                    response = client.get(url, params=retry)
                except Exception as exc:
                    notes.append(f"{host} {symbol}: crumb retry {exc.__class__.__name__}")
                    continue
            if response.status_code == 429:
                notes.append(f"{host} {symbol}: HTTP 429")
                continue
        if response.status_code != 200:
            notes.append(f"{host} {symbol}: HTTP {response.status_code}")
            continue
        try:
            payload = response.json()
        except Exception:
            notes.append(f"{host} {symbol}: non-JSON body")
            continue
        chart = payload.get("chart") or {}
        error = chart.get("error")
        result = chart.get("result")
        if error or not result:
            desc = (error or {}).get("description") or "empty result"
            notes.append(f"{host} {symbol}: {desc}")
            # A real "not found" will not succeed on the other host.
            if error and "not found" in str(desc).lower():
                break
            continue
        frame = _frame_from_yahoo(result[0])
        if frame is None or frame.empty:
            notes.append(f"{host} {symbol}: no OHLC rows")
            continue
        return frame, f"{host} {symbol}: ok ({len(frame)} bars)"
    return None, "; ".join(notes) or f"yahoo {symbol}: no response"


def _frame_from_yahoo(result: dict) -> pd.DataFrame | None:
    stamps = result.get("timestamp") or []
    quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    if not stamps:
        return None
    df = pd.DataFrame(
        {
            "open": quote.get("open"),
            "high": quote.get("high"),
            "low": quote.get("low"),
            "close": quote.get("close"),
            "volume": quote.get("volume"),
        },
        index=pd.to_datetime(stamps, unit="s", utc=True),
    )
    df["volume"] = df["volume"].fillna(0.0)
    df = df.dropna(subset=["close"])
    for col in ("open", "high", "low"):
        df[col] = df[col].fillna(df["close"])
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df


def _stooq_chart(symbol: str, interval: str) -> tuple[pd.DataFrame | None, str]:
    notes = []
    urls = (
        f"https://stooq.com/q/d/l/?s={quote(symbol)}&i={interval}",
        f"https://stooq.pl/q/d/l/?s={quote(symbol)}&i={interval}",
    )
    for url in urls:
        try:
            response = httpx.get(url, headers=_UA, timeout=20.0, follow_redirects=True)
        except Exception as exc:
            notes.append(f"{url}: {exc.__class__.__name__}")
            continue
        text = response.text.lstrip()
        if response.status_code != 200 or not text.lower().startswith("date"):
            notes.append(f"{url}: HTTP {response.status_code} not CSV")
            continue
        try:
            frame = pd.read_csv(io.StringIO(text))
        except Exception as exc:
            notes.append(f"{url}: {exc}")
            continue
        frame.columns = [c.strip().lower() for c in frame.columns]
        if "date" not in frame.columns or "close" not in frame.columns:
            notes.append(f"{url}: missing columns")
            continue
        if "time" in frame.columns:
            stamp = frame["date"].astype(str) + " " + frame["time"].astype(str)
        else:
            stamp = frame["date"].astype(str)
        idx = pd.to_datetime(stamp, utc=True, errors="coerce")
        out = pd.DataFrame(
            {
                "open": pd.to_numeric(frame.get("open"), errors="coerce"),
                "high": pd.to_numeric(frame.get("high"), errors="coerce"),
                "low": pd.to_numeric(frame.get("low"), errors="coerce"),
                "close": pd.to_numeric(frame["close"], errors="coerce"),
                "volume": pd.to_numeric(frame["volume"], errors="coerce") if "volume" in frame.columns else 0.0,
            },
            index=idx,
        )
        out = out.dropna(subset=["close"])
        out = out[out.index.notna()]
        for col in ("open", "high", "low"):
            out[col] = out[col].fillna(out["close"])
        out["volume"] = out["volume"].fillna(0.0)
        out = out[~out.index.duplicated(keep="last")].sort_index()
        if out.empty:
            notes.append(f"{url}: empty")
            continue
        return out, f"{url}: ok ({len(out)} bars)"
    return None, "; ".join(notes) or f"stooq {symbol}: no response"


def _resample_h4(df: pd.DataFrame) -> pd.DataFrame:
    ohlc = (
        df.resample("4h", label="left", closed="left")
        .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
        .dropna(subset=["open", "close"])
    )
    return ohlc


def _last_bar(df: pd.DataFrame) -> str:
    ts = pd.Timestamp(df.index[-1])
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    else:
        ts = ts.tz_convert("UTC")
    return ts.isoformat()
