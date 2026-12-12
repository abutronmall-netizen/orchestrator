class CapitalGuardian:
    def __init__(self):
        self.base_risk = {
            "scalp": 0.5,
            "swing": 1.0,
            "earnings": 0.3
        }

    def evaluate(self, trade):
        risk_pct = self.base_risk.get(trade.trade_type, 0.5)
        reasons = []
        blocked = False

        # Drawdown rules
        if trade.drawdown_pct >= 20:
            blocked = True
            reasons.append("Drawdown > 20% → trading halted")

        elif trade.drawdown_pct >= 10:
            risk_pct *= 0.5
            reasons.append("Drawdown > 10% → reduced risk")

        # Loss streak
        if trade.recent_losses >= 4:
            blocked = True
            reasons.append("4+ losses → mandatory cooldown")

        # Volatility
        if trade.volatility == "high":
            risk_pct *= 0.7
            reasons.append("High volatility")

        # Regime
        if trade.regime == "choppy":
            risk_pct *= 0.6
            reasons.append("Choppy regime")

        risk_pct = max(min(risk_pct, 1.5), 0.1)

        return {
            "trade_allowed": not blocked,
            "allowed_risk_pct": round(risk_pct, 2),
            "risk_state": self._risk_state(blocked, risk_pct),
            "reasons": reasons
        }

    def _risk_state(self, blocked, risk_pct):
        if blocked:
            return "blocked"
        if risk_pct <= 0.3:
            return "capital_protection"
        if risk_pct >= 1.2:
            return "assertive"
        return "neutral"
