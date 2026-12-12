import os
import json
from datetime import datetime

import numpy as np
import pandas as pd
import streamlit as st
import yfinance as yf
from openai import OpenAI


# -----------------------------
# Settings
# -----------------------------
MEMORY_FILE = "portfolio_memory.json"
DEFAULT_LOOKBACK = "6mo"   # for charts / return calculations
PRICE_INTERVAL = "1d"


# -----------------------------
# Memory helpers (optional)
# -----------------------------
def load_memory():
    if os.path.exists(MEMORY_FILE):
        with open(MEMORY_FILE, "r") as f:
            return json.load(f)
    return []

def save_memory(data):
    with open(MEMORY_FILE, "w") as f:
        json.dump(data, f, indent=2)


# -----------------------------
# Data helpers
# -----------------------------
def safe_float(x):
    try:
        return float(x)
    except Exception:
        return None

def fetch_prices(symbols, period=DEFAULT_LOOKBACK, interval=PRICE_INTERVAL):
    """
    Returns a DataFrame of adjusted close prices indexed by date.
    """
    data = yf.download(
        tickers=" ".join(symbols),
        period=period,
        interval=interval,
        auto_adjust=True,
        progress=False,
        group_by="column",
        threads=True,
    )

    # yfinance shape differs for 1 vs many tickers
    if len(symbols) == 1:
        # columns like: Open, High, Low, Close, Volume
        close = data["Close"].to_frame(symbols[0])
    else:
        # MultiIndex columns: ('Close', 'AAPL')...
        close = data["Close"].copy()
        # Ensure columns are just tickers
        close.columns = [c for c in close.columns]
    close = close.dropna(how="all")
    return close

def fetch_company_info(symbol):
    """
    Returns limited info from yfinance. Some fields may be missing.
    """
    t = yf.Ticker(symbol)
    info = {}
    try:
        info = t.info or {}
    except Exception:
        info = {}

    return {
        "symbol": symbol,
        "shortName": info.get("shortName") or info.get("longName"),
        "sector": info.get("sector"),
        "industry": info.get("industry"),
        "marketCap": info.get("marketCap"),
        "beta": info.get("beta"),
        "trailingPE": info.get("trailingPE"),
        "forwardPE": info.get("forwardPE"),
        "dividendYield": info.get("dividendYield"),
    }


# -----------------------------
# Portfolio calculations
# -----------------------------
def compute_portfolio(holdings_df, prices_df):
    """
    holdings_df must include: symbol, shares
    optionally: avg_price
    prices_df columns are symbols; rows are dates; values are prices
    """
    symbols = holdings_df["symbol"].tolist()

    latest_prices = prices_df.iloc[-1].to_dict()
    holdings_df = holdings_df.copy()
    holdings_df["last_price"] = holdings_df["symbol"].map(lambda s: safe_float(latest_prices.get(s)))
    holdings_df["market_value"] = holdings_df["shares"] * holdings_df["last_price"]

    total_value = float(np.nansum(holdings_df["market_value"].values))
    holdings_df["weight"] = holdings_df["market_value"] / total_value if total_value > 0 else np.nan

    # P/L if avg_price is provided
    if "avg_price" in holdings_df.columns and holdings_df["avg_price"].notna().any():
        holdings_df["cost_basis"] = holdings_df["shares"] * holdings_df["avg_price"]
        holdings_df["unrealized_pl"] = holdings_df["market_value"] - holdings_df["cost_basis"]
        holdings_df["unrealized_pl_pct"] = holdings_df["unrealized_pl"] / holdings_df["cost_basis"].replace(0, np.nan)
    else:
        holdings_df["cost_basis"] = np.nan
        holdings_df["unrealized_pl"] = np.nan
        holdings_df["unrealized_pl_pct"] = np.nan

    # Returns
    returns = prices_df.pct_change().dropna(how="all")
    # portfolio daily returns (weighted by current weights)
    w = holdings_df.set_index("symbol")["weight"].reindex(returns.columns).fillna(0.0).values
    portfolio_daily = (returns.fillna(0.0).values @ w)
    portfolio_daily = pd.Series(portfolio_daily, index=returns.index, name="portfolio_return")

    # Simple risk metrics (annualized approx)
    # assumes ~252 trading days
    vol_annual = float(portfolio_daily.std() * np.sqrt(252)) if portfolio_daily.std() == portfolio_daily.std() else np.nan
    ret_total = float((1 + portfolio_daily).prod() - 1) if len(portfolio_daily) else np.nan

    # Correlation matrix
    corr = returns.corr()

    return {
        "holdings": holdings_df,
        "total_value": total_value,
        "portfolio_daily": portfolio_daily,
        "returns": returns,
        "corr": corr,
        "vol_annual": vol_annual,
        "ret_total": ret_total,
    }


# -----------------------------
# LLM narrative
# -----------------------------
def portfolio_report_with_openai(openai_key, summary_payload):
    client = OpenAI(api_key=openai_key)

    prompt = f"""
You are a portfolio analyst. Produce a clear, structured portfolio report for a retail trader/investor.
Be cautious: no financial advice, no buy/sell instructions.

PORTFOLIO DATA (JSON):
{json.dumps(summary_payload, indent=2)}

REQUIREMENTS:
1) Start with a TL;DR (5-7 bullets).
2) Allocation insights:
   - Concentration risks (top holdings by weight)
   - Sector concentration if present
3) Risk snapshot:
   - Mention annualized volatility estimate
   - Mention correlation/clustering if top holdings are highly correlated
4) Performance snapshot:
   - Total return over lookback (if provided)
   - Top winners/losers if unrealized P/L present
5) "What to watch" next week: 5 bullets (macro + company-specific themes).
6) "How to use this" section (educational; no direct recommendations).

Keep it under ~450-700 words.
"""

    resp = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {"role": "system", "content": "You are a careful portfolio analyst. Avoid financial advice."},
            {"role": "user", "content": prompt},
        ],
        temperature=0.3,
    )
    return resp.choices[0].message.content


# -----------------------------
# Streamlit UI
# -----------------------------
st.set_page_config(page_title="📊 Portfolio Analyst Agent", page_icon="📊")
st.title("📊 Portfolio Analyst Agent")
st.caption("Educational analysis only — not financial advice.")

memory = load_memory()

with st.sidebar:
    st.header("🔑 API Key")
    openai_key = st.text_input("OpenAI API Key", type="password")

    st.markdown("---")
    st.subheader("Options")
    lookback = st.selectbox("Lookback period", ["3mo", "6mo", "1y", "2y"], index=1)
    save_to_memory = st.checkbox("Save reports to portfolio_memory.json", value=True)

    st.markdown("---")
    if st.button("🗑 Clear saved reports"):
        save_memory([])
        st.success("Cleared saved reports.")
        st.stop()

st.subheader("1) Upload your portfolio CSV")
uploaded = st.file_uploader("CSV with columns: symbol, shares, avg_price(optional)", type=["csv"])

st.subheader("2) Or paste holdings manually")
example = "AAPL,50,145\nNVDA,10,720\nTSLA,20,230"
manual = st.text_area("Paste lines: SYMBOL,SHARES,AVG_PRICE(optional)", value="", placeholder=example, height=110)

def parse_manual(text):
    rows = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2:
            continue
        symbol = parts[0].upper()
        shares = safe_float(parts[1])
        avg_price = safe_float(parts[2]) if len(parts) >= 3 else None
        if symbol and shares and shares > 0:
            rows.append({"symbol": symbol, "shares": shares, "avg_price": avg_price})
    return pd.DataFrame(rows)

holdings_df = None

if uploaded is not None:
    try:
        holdings_df = pd.read_csv(uploaded)
    except Exception as e:
        st.error(f"Could not read CSV: {e}")

elif manual.strip():
    holdings_df = parse_manual(manual)

if holdings_df is not None:
    # normalize columns
    holdings_df.columns = [c.strip().lower() for c in holdings_df.columns]
    if "symbol" not in holdings_df.columns or "shares" not in holdings_df.columns:
        st.error("CSV must include at least: symbol, shares")
        st.stop()

    holdings_df["symbol"] = holdings_df["symbol"].astype(str).str.upper().str.strip()
    holdings_df["shares"] = holdings_df["shares"].apply(safe_float)
    holdings_df = holdings_df.dropna(subset=["symbol", "shares"])
    holdings_df = holdings_df[holdings_df["shares"] > 0]

    if "avg_price" in holdings_df.columns:
        holdings_df["avg_price"] = holdings_df["avg_price"].apply(safe_float)

    symbols = holdings_df["symbol"].unique().tolist()
    if not symbols:
        st.error("No valid symbols found.")
        st.stop()

    st.markdown("### Your Holdings")
    st.dataframe(holdings_df, use_container_width=True)

    if st.button("Generate Portfolio Report", disabled=not openai_key):
        try:
            with st.spinner("Fetching market data and analyzing..."):
                prices = fetch_prices(symbols, period=lookback)
                if prices.empty:
                    st.error("No price data returned. Check tickers.")
                    st.stop()

                results = compute_portfolio(holdings_df, prices)

                # Enrich sector info
                info_rows = [fetch_company_info(s) for s in symbols]
                info_df = pd.DataFrame(info_rows)
                holdings_enriched = results["holdings"].merge(info_df, on="symbol", how="left")

                # Sector allocation
                sector_alloc = None
                if "sector" in holdings_enriched.columns and holdings_enriched["sector"].notna().any():
                    sector_alloc = (
                        holdings_enriched.groupby("sector")["market_value"]
                        .sum()
                        .sort_values(ascending=False)
                    )

                # Build compact payload for LLM
                top_holdings = (
                    holdings_enriched.sort_values("weight", ascending=False)
                    .head(8)[["symbol", "shares", "last_price", "market_value", "weight", "sector", "beta", "trailingPE", "unrealized_pl", "unrealized_pl_pct"]]
                    .replace({np.nan: None})
                    .to_dict(orient="records")
                )

                # Correlation: show top correlated pairs among top holdings
                corr = results["corr"].copy()
                corr_pairs = []
                cols = corr.columns.tolist()
                for i in range(len(cols)):
                    for j in range(i + 1, len(cols)):
                        c = corr.iloc[i, j]
                        if pd.notna(c):
                            corr_pairs.append((cols[i], cols[j], float(c)))
                corr_pairs = sorted(corr_pairs, key=lambda x: abs(x[2]), reverse=True)[:10]

                payload = {
                    "as_of": datetime.now().isoformat(),
                    "lookback": lookback,
                    "total_value": results["total_value"],
                    "total_return_lookback": results["ret_total"],
                    "annualized_volatility_est": results["vol_annual"],
                    "top_holdings": top_holdings,
                    "sector_allocation": sector_alloc.to_dict() if sector_alloc is not None else None,
                    "top_correlation_pairs": corr_pairs,
                    "notes": [
                        "Returns/volatility are simple estimates based on daily closes for the selected lookback.",
                        "Some yfinance metadata (sector/beta/PE) may be missing or approximate."
                    ]
                }

                report = portfolio_report_with_openai(openai_key, payload)

            st.success("Report generated!")
            st.subheader("🧠 AI Portfolio Report")
            st.write(report)

            st.markdown("---")
            st.subheader("📌 Key Metrics")
            colA, colB, colC = st.columns(3)
            colA.metric("Total Value", f"${results['total_value']:,.2f}" if results["total_value"] else "—")
            colB.metric("Lookback Return", f"{results['ret_total']*100:.2f}%" if results["ret_total"] == results["ret_total"] else "—")
            colC.metric("Ann. Volatility (est.)", f"{results['vol_annual']*100:.2f}%" if results["vol_annual"] == results["vol_annual"] else "—")

            st.subheader("📈 Portfolio Value (approx)")
            # Build an approximate portfolio value series from returns
            base = results["total_value"]
            val_series = (1 + results["portfolio_daily"]).cumprod() * base
            st.line_chart(val_series)

            st.subheader("🧾 Holdings Breakdown")
            st.dataframe(
                holdings_enriched.sort_values("weight", ascending=False),
                use_container_width=True
            )

            if sector_alloc is not None:
                st.subheader("🏷 Sector Allocation")
                st.bar_chart(sector_alloc)

            st.subheader("🔗 Correlation (Daily returns)")
            st.dataframe(results["corr"].round(2), use_container_width=True)

            # Save report
            if save_to_memory:
                mem = load_memory()
                mem.append({
                    "timestamp": datetime.now().isoformat(),
                    "lookback": lookback,
                    "payload": payload,
                    "report": report
                })
                save_memory(mem)

        except Exception as e:
            st.error(f"Error: {e}")

st.markdown("---")
st.subheader("📚 Saved Reports")
if memory:
    for item in reversed(memory[-10:]):
        st.caption(item.get("timestamp", ""))
        with st.expander(f"View report ({item.get('lookback','')})"):
            st.write(item.get("report", ""))
else:
    st.write("No saved reports yet.")
