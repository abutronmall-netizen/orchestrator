"""Import vendored agents without cross-agent sys.modules collisions.

Several QuantTradingOS repos publish a top-level ``app`` or ``src`` package.
On a long-lived Fluid Compute instance those names would stick in sys.modules
after the first request. This loader pins the agent directory to the front of
sys.path and drops cached modules that belong to a different checkout.

Streamlit is imported at module scope by the agent UIs and then runs the UI
during import. Hobby deploys do not install Streamlit. A stub satisfies those
imports so the pure functions (compute_portfolio, get_company_news, ...) load.
OpenAI and Finnhub calls stay in those functions and are handled by the API.
"""

from __future__ import annotations

import importlib
import sys
import threading
import types
from pathlib import Path

try:
    from orchestrator.paths import agent_dir as _agent_dir
except ImportError:
    from paths import agent_dir as _agent_dir

_LOCK = threading.Lock()

# Top-level names agents inject via sys.path. qtos-core's backtesting and
# qtos_core packages are unique and are not evicted.
_AGENT_TOP_LEVEL = frozenset(
    {
        "src",
        "app",
        "agent",
        "rules",
        "schemas",
        "risk_engine",
        "stop_loss",
        "position_sizer",
        "coach",
        "utils",
    }
)


class _Widget:
    """Stand-in for a Streamlit column or context manager."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __getattr__(self, name):
        def _call(*args, **kwargs):
            return _widget_return(name, args, kwargs)
        return _call


def _widget_return(name: str, args: tuple, kwargs: dict):
    if name in {"text_input", "text_area"}:
        return ""
    if name in {"button", "checkbox", "toggle"}:
        return bool(kwargs.get("value", False)) if name == "checkbox" else False
    if name == "file_uploader":
        return None
    if name == "selectbox":
        options = None
        if len(args) >= 2:
            options = args[1]
        options = kwargs.get("options", options) or []
        index = kwargs.get("index", args[2] if len(args) >= 3 else 0) or 0
        if isinstance(options, (list, tuple)) and options:
            return options[int(index)]
        return None
    if name == "slider":
        if "value" in kwargs:
            return kwargs["value"]
        if len(args) >= 2:
            return args[1]
        return 0
    if name == "number_input":
        if "value" in kwargs:
            return kwargs["value"]
        return 0
    if name == "columns":
        spec = args[0] if args else kwargs.get("spec", 1)
        count = spec if isinstance(spec, int) else len(spec)
        return tuple(_Widget() for _ in range(count))
    if name in {"sidebar", "spinner", "expander", "form", "container", "empty"}:
        return _Widget()
    return None


class _StreamlitModule(types.ModuleType):
    __stub__ = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        # st.sidebar is a context manager. st.spinner(...) and st.expander(...) are called.
        if name == "sidebar":
            return _Widget()

        def _call(*args, **kwargs):
            return _widget_return(name, args, kwargs)

        return _call


def _ensure_streamlit_stub() -> None:
    existing = sys.modules.get("streamlit")
    if existing is not None:
        return
    try:
        import streamlit  # noqa: F401
        return
    except ImportError:
        pass
    sys.modules["streamlit"] = _StreamlitModule("streamlit")


def _belongs_to(mod, directory: Path) -> bool:
    location = getattr(mod, "__file__", None)
    if location:
        try:
            return Path(location).resolve().is_relative_to(directory)
        except (OSError, ValueError):
            return False
    search = getattr(mod, "__path__", None)
    if search:
        try:
            return Path(search[0]).resolve().is_relative_to(directory)
        except (OSError, ValueError, IndexError):
            return False
    return False


def _evict_foreign_modules(directory: Path) -> None:
    for name in list(sys.modules):
        top = name.split(".", 1)[0]
        if top not in _AGENT_TOP_LEVEL:
            continue
        mod = sys.modules.get(name)
        if mod is None:
            continue
        if not _belongs_to(mod, directory):
            del sys.modules[name]


def load_agent_module(agent_name: str, module: str):
    """Import ``module`` from the named agent checkout."""
    directory = _agent_dir(agent_name).resolve()
    with _LOCK:
        _ensure_streamlit_stub()
        _evict_foreign_modules(directory)
        entry = str(directory)
        if entry in sys.path:
            sys.path.remove(entry)
        sys.path.insert(0, entry)
        return importlib.import_module(module)


def import_agent_attr(agent_name: str, module: str, attr: str):
    return getattr(load_agent_module(agent_name, module), attr)
