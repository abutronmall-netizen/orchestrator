import os
import json
from datetime import datetime, timedelta, date
from typing import Dict, Any, List, Optional

import requests
import pandas as pd
import streamlit as st
from openai import OpenAI


# =============================
# Files (JSON-based context)
# =============================
CONTEXT_FILE = "context.json"
ALERTS_FILE = "alerts.json"


# =============================
# Utilities
# =============================
def read_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default
    return default

def write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

def load_context():
    return read_json(CONTEXT_FILE, {"users": {}})

def save_context(ctx):
    write_json(CONTEXT_FILE, ctx)

def load_alerts():
    return read_json(ALERTS_FILE, {"alerts": []})

def save_alerts(alerts):
    write_json(ALERTS_FILE, alerts)


# =============================
# Finnhub: Company News ONLY
# =============================
FINNHUB_BASE = "https://finnhub.io/api/v1"

def get_company_news(symbol: str, api_key: str, days: int = 3) -> List[dict]:
    to_dt = date.today()
    from_dt = to_dt - timedelta(days=days)

    url = f"{FINNHUB_BASE}/company-news"
    params = {
        "symbol": symbol.upper(),
        "from": from_dt.isoformat(),
        "to": to_dt.isoformat(),
        "token": api_key,
    }
    r = requests.get(url, params=params, timeout=30)
    r.raise_for_status()
    return r.json() or []


# =============================
# LLM Sentiment Inference
# =============================
def infer_sentiment(openai_key: str, symbol: str, news: list) -> dict:
    """
    Returns:
    {
      score: float (-1 to +1),
      confidence: low|medium|high,
      explanation: str
    }
    """
    client = OpenAI(api_key=openai_key)

    headlines = [
        {
            "headline": n.get("headline"),
            "summary": n.get("summary"),
            "source": n.get("source")
        }
        for n in news[:12]
    ]

    prompt = f"""
You are a financial news sentiment analyzer.

Infer the overall sentiment for {symbol} based on the news below.

Rules:
- score between -1 (very bearish) and +1 (very bullish)
- be conservative
- output VALID JSON ONLY

Format:
{{
  "score": float,
  "confidence": "low|medium|high",
  "explanation": "short explanation"
}}

News:
{json.dumps(headlines, indent=2)}
"""

    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {"role": "system", "content": "Return JSON only."},
            {"role": "user", "content": prompt}
        ],
        temperature=0.2
    )

    return json.loads(response.choices[0].message.content)


# =============================
# Shift Detection
# =============================
def sentiment_shift(prev: dict, curr: dict, threshold: float) -> bool:
    if not prev:
        return False
    return abs(curr["score"] - prev["score"]) >= threshold


# =============================
# Disabled Notification Stubs
# =============================
def send_email_stub(*args, **kwargs):
    return False

def send_chat_stub(*args, **kwargs):
    return False


# =============================
# Streamlit UI
# =============================
st.set_page_config(page_title="📰📈 Sentiment Shift Alert Agent", page_icon="📈")
st.title("📰📈 Sentiment Shift Alert Agent")
st.caption("Detects significant news sentiment shifts using Finnhub + OpenAI (JSON-based context).")

context = load_context()
alerts_db = load_alerts()

with st.sidebar:
    st.header("🔑 API Keys")
    finnhub_key = st.text_input("Finnhub API Key", type="password")
    openai_key = st.text_input("OpenAI API Key", type="password")

    st.divider()
    user_id = st.text_input("User ID", value="default")

    if user_id not in context["users"]:
        context["users"][user_id] = {
            "watchlist": ["AAPL", "MSFT", "NVDA"],
            "threshold": 0.25,
            "last_seen": {}
        }

    user_ctx = context["users"][user_id]

    st.subheader("Watchlist")
    watchlist_text = st.text_area(
        "Tickers (comma-separated)",
        ", ".join(user_ctx["watchlist"]),
        height=80
    )
    user_ctx["watchlist"] = [s.strip().upper() for s in watchlist_text.split(",") if s.strip()]

    user_ctx["threshold"] = st.slider(
        "Sentiment shift threshold",
        min_value=0.1,
        max_value=1.0,
        value=float(user_ctx.get("threshold", 0.25)),
        step=0.05
    )

    st.divider()
    st.subheader("Notifications")
    st.checkbox("In-app alerts", value=True, disabled=True)
    st.checkbox("Email alerts (stub)", disabled=True)
    st.checkbox("Chat alerts (stub)", disabled=True)

    if st.button("💾 Save Context"):
        save_context(context)
        st.success("Context saved")


# =============================
# Run Scan
# =============================
st.subheader("Run Sentiment Scan")

if st.button("🔎 Scan Now", disabled=not (finnhub_key and openai_key)):
    new_alerts = []
    threshold = user_ctx["threshold"]

    with st.spinner("Fetching news and inferring sentiment..."):
        for symbol in user_ctx["watchlist"]:
            try:
                news = get_company_news(symbol, finnhub_key, days=3)
                if not news:
                    continue

                curr = infer_sentiment(openai_key, symbol, news)
                prev = user_ctx["last_seen"].get(symbol)

                if sentiment_shift(prev, curr, threshold):
                    alert = {
                        "id": f"{user_id}:{symbol}:{datetime.now().isoformat()}",
                        "user_id": user_id,
                        "symbol": symbol,
                        "timestamp": datetime.now().isoformat(),
                        "previous": prev,
                        "current": curr,
                        "acknowledged": False
                    }
                    new_alerts.append(alert)

                user_ctx["last_seen"][symbol] = {
                    **curr,
                    "timestamp": datetime.now().isoformat()
                }

            except Exception as e:
                st.warning(f"{symbol}: {e}")

    if new_alerts:
        alerts_db["alerts"].extend(new_alerts)
        save_alerts(alerts_db)
        st.success(f"🚨 {len(new_alerts)} alert(s) created")
    else:
        st.info("No significant sentiment shifts detected.")

    save_context(context)


# =============================
# Alerts Feed
# =============================
st.subheader("📣 Alerts")

user_alerts = [
    a for a in alerts_db["alerts"]
    if a["user_id"] == user_id
]

user_alerts = sorted(user_alerts, key=lambda x: x["timestamp"], reverse=True)

if not user_alerts:
    st.write("No alerts yet.")
else:
    for alert in user_alerts:
        status = "✅ ACK" if alert["acknowledged"] else "🟠 NEW"
        with st.expander(f"{status} {alert['symbol']} — {alert['timestamp']}"):
            st.json(alert["current"])

            if not alert["acknowledged"]:
                if st.button(f"Acknowledge {alert['id']}"):
                    alert["acknowledged"] = True
                    save_alerts(alerts_db)
                    st.experimental_rerun()


# =============================
# Debug
# =============================
with st.expander("🔍 Context (Debug)"):
    st.json(context["users"][user_id])
