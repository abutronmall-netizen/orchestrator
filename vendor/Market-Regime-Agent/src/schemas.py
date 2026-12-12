from dataclasses import dataclass, asdict
from typing import List, Dict, Any, Optional
from datetime import datetime

@dataclass
class SignalSnapshot:
    asof: str
    trend: str                 # "Up" | "Down"
    trend_strength: float      # normalized MA spread
    realized_vol_annual: float
    breadth_pct_above_ma50: float
    risk_on_off: str           # "Risk-On" | "Risk-Off"
    risk_on_off_score: float   # log ratio change SPY/TLT over vol_window

@dataclass
class RegimeDecision:
    asof: str
    label: str                 # e.g. "Risk-Off / High Vol / Downtrend / Weak Breadth"
    confidence: float          # 0..1
    drivers: List[str]
    implications: List[str]
    signals: SignalSnapshot

@dataclass
class MemoryState:
    version: int
    last_regime_label: Optional[str]
    last_regime_asof: Optional[str]
    last_alert_asof: Optional[str]
    history: List[Dict[str, Any]]  # serialized RegimeDecision dicts

def to_dict(obj) -> Dict[str, Any]:
    return asdict(obj)

def now_iso() -> str:
    return datetime.utcnow().isoformat()
