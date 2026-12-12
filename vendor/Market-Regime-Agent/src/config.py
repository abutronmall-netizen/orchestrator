from dataclasses import dataclass

@dataclass(frozen=True)
class RegimeConfig:
    ma_fast: int = 50
    ma_slow: int = 200
    vol_window: int = 20

    trend_strong_z: float = 0.00
    vol_high_annual: float = 0.25
    breadth_weak: float = 0.40
    riskoff_edge: float = 0.00

    min_days_between_alerts: int = 3
