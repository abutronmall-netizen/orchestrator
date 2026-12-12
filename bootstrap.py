"""Make this repo importable as the `orchestrator` package.

Classic layout: the directory is named orchestrator and sits next to sibling
agent checkouts, so `uvicorn orchestrator.api:app` already works.

Vercel layout: the project root is this directory (not a folder named
orchestrator). Register a package whose __path__ is this directory so
`from orchestrator.run import ...` still resolves.
"""

from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent


def ensure_orchestrator_package() -> None:
    existing = sys.modules.get("orchestrator")
    if existing is not None and getattr(existing, "__path__", None):
        return
    if HERE.name == "orchestrator":
        parent = str(HERE.parent)
        if parent not in sys.path:
            sys.path.insert(0, parent)
        return
    pkg = types.ModuleType("orchestrator")
    pkg.__path__ = [str(HERE)]  # type: ignore[attr-defined]
    pkg.__file__ = str(HERE / "__init__.py")
    pkg.__package__ = "orchestrator"
    sys.modules["orchestrator"] = pkg
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))


def load_local(name: str):
    """Import a sibling module in either the package layout or the flat layout."""
    ensure_orchestrator_package()
    try:
        return importlib.import_module(f"orchestrator.{name}")
    except ImportError:
        return importlib.import_module(name)
