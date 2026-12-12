import streamlit as st
from schemas import TradeInput
from risk_engine import CapitalGuardian
from stop_loss import calculate_stop_loss
from position_sizer import calculate_position_size
from coach import explain_decision

st.set_page_config(page_title="Capital Guardian Agent", layout="centered")
st.title("🛡️ Capital Guardian Agent")

guardian = CapitalGuardian()

with st.form("trade_form"):
    account_size = st.number_input("Account Size ($)", 1000, 1_000_000, 10000)
    price = st.number_input("Instrument Price", value=100.0)
    atr = st.number_input("ATR", value=2.0)
    drawdown = st.slider("Drawdown %", 0.0, 30.0, 5.0)
    volatility = st.selectbox("Volatility", ["low", "normal", "high"])
    regime = st.selectbox("Regime", ["trend", "range", "choppy"])
    trade_type = st.selectbox("Trade Type", ["scalp", "swing", "earnings"])
    losses = st.number_input("Recent Losses", 0, 5, 1)

    submit = st.form_submit_button("Evaluate Trade")

if submit:
    trade = TradeInput(
        account_size=account_size,
        drawdown_pct=drawdown,
        volatility=volatility,
        regime=regime,
        trade_type=trade_type,
        recent_losses=losses
    )

    decision = guardian.evaluate(trade)

    st.subheader("Risk Decision")
    st.json(decision)

    if not decision["trade_allowed"]:
        st.error("🚫 Trade Blocked")
    else:
        stop = calculate_stop_loss(atr, regime, trade_type)
        size = calculate_position_size(
            account_size,
            decision["allowed_risk_pct"],
            stop,
            price
        )

        st.success("✅ Trade Allowed")
        st.write(f"**Stop Loss Distance:** {stop}")
        st.write(f"**Position Size:** {size}")

        with st.expander("🧠 Coach Explanation"):
            explanation = explain_decision(decision, trade)
            st.write(explanation)
