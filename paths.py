"""Resolve agent checkouts, demo data, and a writable state directory.

Vendored agents live in ``vendor/`` so this repo can run on Vercel without
sibling clones. A classic multi-repo workspace (agents next to ``orchestrator/``)
is still used when ``vendor/`` is absent.
"""

from __future__ import annotations

import os
from pathlib import Path

HERE = Path(__file__).resolve().parent

_AGENT_MARKERS = (
    "Market-Regime-Agent",
    "Portfolio-Analyst-Agent",
    "Capital-Allocation-Agent",
    "Capital-Guardian-Agent",
    "qtos-core",
)


def workspace_root() -> Path:
    """Directory that contains agent folders (Market-Regime-Agent, qtos-core, ...)."""
    vendor = HERE / "vendor"
    if (vendor / "Market-Regime-Agent").is_dir():
        return vendor
    if (HERE / "Market-Regime-Agent").is_dir():
        return HERE
    parent = HERE.parent
    if (parent / "Market-Regime-Agent").is_dir():
        return parent
    return vendor


def agent_dir(name: str) -> Path:
    path = workspace_root() / name
    if not path.is_dir():
        raise ImportError(
            f"{name} is not available at {path}. "
            "Expected a vendored copy under vendor/ or a sibling checkout."
        )
    return path


def default_prices() -> Path:
    """Prefer the bundled demo series. The upstream sample has only two rows."""
    offline = HERE / "data" / "offline_prices.csv"
    if offline.is_file():
        return offline
    return workspace_root() / "Market-Regime-Agent" / "data" / "sample_prices.csv"


def default_holdings() -> Path:
    return workspace_root() / "Portfolio-Analyst-Agent" / "portfolio.csv"


def default_config() -> Path:
    return workspace_root() / "Capital-Allocation-Agent" / "config.yaml"


def default_plan() -> Path:
    return workspace_root() / "Execution-Discipline-Agent" / "data" / "plan.example.json"


def default_ohlcv() -> Path:
    return workspace_root() / "qtos-core" / "examples" / "data" / "sample_ohlcv.csv"


def on_vercel() -> bool:
    return bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))


def state_dir() -> Path:
    """Directory for regime/discipline memory. /tmp on Vercel (read-only app dir)."""
    override = os.environ.get("QTOS_STATE_DIR", "").strip()
    if override:
        preferred = Path(override)
    elif on_vercel():
        preferred = Path("/tmp/qtos-state")
    else:
        preferred = HERE / "state"
    return _writable(preferred)


def _writable(path: Path) -> Path:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return path
    except OSError:
        fallback = Path("/tmp/qtos-state")
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def vendored_agents() -> dict[str, bool]:
    root = workspace_root()
    return {name: (root / name).is_dir() for name in _AGENT_MARKERS}
