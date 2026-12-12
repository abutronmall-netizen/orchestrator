from dataclasses import dataclass

@dataclass
class TradeInput:
    account_size: float
    drawdown_pct: float
    volatility: str
    regime: str
    trade_type: str
    recent_losses: int
