import os
import json
from datetime import datetime, timedelta, date

import requests
import pandas as pd
import yfinance as yf
import streamlit as st
from openai import OpenAI

MEMORY_FILE = "memory.json"

# -----------------------------
# Memory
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
# Finnhub helpers
# -----------------------------
def finnhub_get_insider_transactions(symbol: str, api_key: str, days: int = 90) -> dict:
    to_dt = date.today()
    from_dt = to_dt - timedelta(days=days)

    url = "https://finnhub.io/api/v1/stock/insider-transactions"
    params = {
        "symbol": symbol.upper(),
        "from": from_dt.isoformat(),
        "to": to_dt.isoformat(),
        "token": api_key,
    }
    r = requests.get(url, params=params, timeout=30)
    r.raise_for_status()
    return r.json()

def finnhub_get_company_news(symbol: str, api_key: str, days: int = 7) -> list:
    to_dt = date.today()
    from_dt = to_dt - timedelta(days=days)

    url = "https://finnhub.io/api/v1/company-news"
    params = {
        "symbol": symbol.upper(),
        "from": from_dt.isoformat(),
        "to": to_dt.isoformat(),
        "token": api_key,
    }
    r = requests.get(url, params=params, timeout=30)
    r.raise_for_status()
    return r.json()

# -----------------------------
# Market data helpers
# -----------------------------
def get_price_snapshot(symbol: str) -> dict:
    t = yf.Ticker(symbol.upper())
    hist = t.history(period="6mo", interval="1d")

    if hist is None or hist.empty:
        raise ValueError("No price history found from yfinance.")

    close = hist["Close"].dropna()
    last_close = float(close.iloc[-1])

    # Simple moving averages
    sma_50 = float(close.rolling(50).mean().iloc[-1]) if len(close) >= 50 else None
    sma_200 = float(close.rolling(200).mean().iloc[-1]) if len(close) >= 200 else None

    # Basic info (yfinance can be spotty; handle safely)
    info = {}
    try:
        info = t.info or {}
    except Exception:
        info = {}

    return {
        "symbol": symbol.upper(),
        "last_close": last_close,
        "sma_50": sma_50,
        "sma_200": sma_200,
        "market_cap": info.get("marketCap"),
        "sector": info.get("sector"),
        "industry": info.get("industry"),
        "52w_high": info.get("fiftyTwoWeekHigh"),
        "52w_low": info.get("fiftyTwoWeekLow"),
        "avg_volume": info.get("averageVolume"),
    }

# -----------------------------
# LLM report
# -----------------------------
def build_report_with_openai(openai_key: str, symbol: str, price: dict, insider_df: pd.DataFrame, news_df: pd.DataFrame) -> str:
    client = OpenAI(api_key=openai_key)

    # Keep prompts compact but informative
    insider_summary_rows = insider_df.head(25).to_dict(orient="records") if not insider_df.empty else []
    news_summary_rows = news_df.head(15).to_dict(orient="records") if not news_df.empty else []

    prompt = f"""
You are a trading research copilot. Produce a structured, cautious report (not financial advice).

Stock: {symbol}

PRICE SNAPSHOT:
- Last close: {price.get('last_close')}
- 50D SMA: {price.get('sma_50')}
- 200D SMA: {price.get('sma_200')}
- 52w low/high: {price.get('52w_low')} / {price.get('52w_high')}
- Market cap: {price.get('market_cap')}
- Sector/Industry: {price.get('sector')} / {price.get('industry')}

INSIDER TRANSACTIONS (most recent first; may include buys/sells):
{json.dumps(insider_summary_rows, indent=2)}

RECENT NEWS (most recent first):
{json.dumps(news_summary_rows, indent=2)}

REQUIREMENTS:
1) Start with a 4–6 bullet "TL;DR".
2) Insider Activity:
   - Highlight notable insider BUYS (bigger is more important).
   - Note if activity is mostly sells and say why sells are less informative.
   - Mention clustering (multiple insiders buying around same time) if seen.
3) News Catalysts:
   - Summarize key themes and whether they’re bullish/bearish/mixed.
4) Technical Context:
   - Comment on last close vs 50D/200D SMA (trend).
5) Risks & What to Watch next week (bullets).
6) End with a short "How I’d use this info" section for a trader/investor, WITHOUT giving direct buy/sell instructions.
"""

    resp = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {"role": "system", "content": "You write clear, structured market research. Avoid financial advice."},
            {"role": "user", "content": prompt},
        ],
        temperature=0.3,
    )
    return resp.choices[0].message.content

# -----------------------------
# Streamlit UI
# -----------------------------
st.set_page_config(page_title="📈 Insider Intelligence Agent", page_icon="📈")
st.title("📈 Insider Intelligence Agent")
st.write("Enter a stock ticker to get **insider buys/sells + recent news + price context** and an AI-generated report.")

memory = load_memory()

with st.sidebar:
    st.header("🔑 API Keys")
    openai_key = st.text_input("OpenAI API Key", type="password")
    finnhub_key = st.text_input("Finnhub API Key", type="password")

    st.markdown("---")
    st.caption("Tip: Add `memory.json` to .gitignore so your saved reports don’t get committed.")

symbol = st.text_input("Ticker (e.g., AAPL, TSLA, NVDA)", "").strip().upper()
col1, col2, col3 = st.columns(3)
insider_days = col1.number_input("Insider lookback (days)", min_value=7, max_value=365, value=90, step=7)
news_days = col2.number_input("News lookback (days)", min_value=1, max_value=30, value=7, step=1)
save_report = col3.checkbox("Save report to memory.json", value=True)

if st.button("Generate Research Report", disabled=not (openai_key and finnhub_key and symbol)):
    try:
        with st.spinner("Fetching data and generating report..."):
            # Price context (yfinance)
            price = get_price_snapshot(symbol)

            # Insider transactions (Finnhub)
            insider_json = finnhub_get_insider_transactions(symbol, finnhub_key, days=int(insider_days))
            insider_rows = insider_json.get("data", []) or []
            insider_df = pd.DataFrame(insider_rows)

            # Company news (Finnhub)
            news_rows = finnhub_get_company_news(symbol, finnhub_key, days=int(news_days)) or []
            news_df = pd.DataFrame(news_rows)

            # Normalize news columns
            if not news_df.empty:
                # Keep only key columns if present
                keep = [c for c in ["datetime", "headline", "source", "url", "summary"] if c in news_df.columns]
                news_df = news_df[keep].copy()
                if "datetime" in news_df.columns:
                    # Finnhub returns unix timestamps (seconds)
                    news_df["datetime"] = pd.to_datetime(news_df["datetime"], unit="s", errors="coerce")

            # Generate LLM report
            report = build_report_with_openai(openai_key, symbol, price, insider_df, news_df)

        st.success("Report generated!")
        st.subheader("🧠 AI Research Report")
        st.write(report)

        st.markdown("---")
        st.subheader("📊 Price Snapshot")
        st.json(price)

        st.subheader("🧾 Insider Transactions (raw)")
        if insider_df.empty:
            st.info("No insider transactions returned for this period.")
        else:
            st.dataframe(insider_df.head(100), use_container_width=True)

        st.subheader("📰 Recent News (raw)")
        if news_df.empty:
            st.info("No company news returned for this period (Finnhub company news is mainly NA coverage).")
        else:
            st.dataframe(news_df.head(50), use_container_width=True)

        # Save to memory
        if save_report:
            # Avoid duplicate entries: same symbol + same day
            today = date.today().isoformat()
            already = any((m.get("symbol") == symbol and (m.get("date") == today)) for m in memory)

            if not already:
                memory.append({
                    "symbol": symbol,
                    "date": today,
                    "timestamp": datetime.now().isoformat(),
                    "price": price,
                    "report": report,
                })
                save_memory(memory)
            else:
                st.info("A report for this ticker already exists in memory for today; not saving duplicate.")

    except requests.HTTPError as e:
        st.error(f"Finnhub request failed: {e}")
        st.caption("Double-check your Finnhub API key and rate limits.")
    except Exception as e:
        st.error(f"Error: {e}")

st.markdown("---")
st.subheader("📚 Saved Reports (memory.json)")
if memory:
    for item in reversed(memory[-10:]):
        st.markdown(f"**{item.get('symbol','')}** — {item.get('date','')}")
        st.caption(item.get("timestamp", ""))
        with st.expander("View report"):
            st.write(item.get("report", ""))
else:
    st.write("No saved reports yet.")
