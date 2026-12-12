import json
from pathlib import Path
from typing import Optional
from .schemas import MemoryState

DEFAULT_STATE = MemoryState(
    version=1,
    last_regime_label=None,
    last_regime_asof=None,
    last_alert_asof=None,
    history=[]
)

def load_memory(path: str) -> MemoryState:
    p = Path(path)
    if not p.exists():
        return DEFAULT_STATE
    data = json.loads(p.read_text())
    return MemoryState(
        version=data.get("version", 1),
        last_regime_label=data.get("last_regime_label"),
        last_regime_asof=data.get("last_regime_asof"),
        last_alert_asof=data.get("last_alert_asof"),
        history=data.get("history", [])
    )

def save_memory(path: str, state: MemoryState) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state.__dict__, indent=2))
