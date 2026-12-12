import os

def explain_decision(decision, trade):
    """Explain the risk decision. Uses OpenAI if API key is set; otherwise returns a structured summary."""
    reasons = decision.get("reasons", [])
    state = decision.get("risk_state", "neutral")
    risk_pct = decision.get("allowed_risk_pct", 0)

    reasons_text = "; ".join(reasons) if reasons else "No specific adjustments."
    fallback = (
        f"**Risk posture:** {state}\n\n"
        f"**Allowed risk:** {risk_pct}% of account\n\n"
        f"**Reasons:** {reasons_text}"
    )

    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        return fallback + "\n\n_Set OPENAI_API_KEY for AI coaching._"

    try:
        from openai import OpenAI
        client = OpenAI()
        prompt = f"""
You are a professional trading risk coach.

Trade context:
- Account size: {trade.account_size}
- Drawdown: {trade.drawdown_pct}%
- Regime: {trade.regime}
- Volatility: {trade.volatility}
- Trade type: {trade.trade_type}

Risk decision:
{decision}

Explain this decision clearly and firmly to the trader.
"""
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.4
        )
        return response.choices[0].message.content
    except Exception as e:
        return fallback + f"\n\n_Coaching unavailable: {e}_"
