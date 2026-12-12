import pandas as pd
from typing import Optional
from datetime import datetime

from .config import RegimeConfig
from .memory import load_memory, save_memory
from .schemas import MemoryState, RegimeDecision, to_dict
from .regime import decide


class MarketRegimeAgent:
    def __init__(
        self,
        memory_path: str = "state/memory.json",
        cfg: Optional[RegimeConfig] = None
    ):
        self.memory_path = memory_path
        self.cfg = cfg or RegimeConfig()
        self.memory: MemoryState = load_memory(memory_path)

    def observe(self, prices_wide: pd.DataFrame) -> pd.DataFrame:
        if "date" not in prices_wide.columns:
            raise ValueError("Expected a 'date' column in prices_wide.")
        return prices_wide.copy()

    def reason(self, prices_wide: pd.DataFrame) -> RegimeDecision:
        return decide(prices_wide, self.cfg)

    def act(self, decision: RegimeDecision) -> dict:
        changed = (
            self.memory.last_regime_label is not None
            and decision.label != self.memory.last_regime_label
        )

        should_alert = False
        if changed:
            if self.memory.last_alert_asof is None:
                should_alert = True
            else:
                last = datetime.fromisoformat(self.memory.last_alert_asof)
                asof = datetime.fromisoformat(decision.asof)
                should_alert = (asof - last).days >= self.cfg.min_days_between_alerts

        return {
            "changed": changed,
            "should_alert": should_alert
        }

    def remember(self, decision: RegimeDecision, action_result: dict) -> None:
        self.memory.last_regime_label = decision.label
        self.memory.last_regime_asof = decision.asof

        if action_result.get("should_alert"):
            self.memory.last_alert_asof = decision.asof

        self.memory.history.append(to_dict(decision))
        self.memory.history = self.memory.history[-200:]

        save_memory(self.memory_path, self.memory)

    def run(self, prices_wide: pd.DataFrame):
        observed = self.observe(prices_wide)
        decision = self.reason(observed)
        action = self.act(decision)
        self.remember(decision, action)
        return decision, action
