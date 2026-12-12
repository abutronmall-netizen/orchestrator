"""
FastAPI app for the orchestrator pipeline and all agents.

Run from QuantTradingOS repo root:
  uvicorn orchestrator.api:app --reload --host 0.0.0.0 --port 8000

Swagger UI:  http://localhost:8000/docs
OpenAPI JSON: http://localhost:8000/openapi.json
"""

from __future__ import annotations

import io
import logging
import math
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

try:
    from orchestrator.bootstrap import ensure_orchestrator_package, load_local
except ImportError:
    from bootstrap import ensure_orchestrator_package, load_local

ensure_orchestrator_package()
_paths = load_local("paths")
_loader = load_local("agent_loader")
_skills = load_local("skill_traversal")
traverse_skill_graph = _skills.traverse_skill_graph
get_verified_performance = _skills.get_verified_performance
format_skill_context = _skills.format_skill_context

LOG = logging.getLogger("orchestrator.api")

# Workspace that holds vendored (or sibling) agent checkouts.
ROOT = _paths.workspace_root()


class DecisionRequest(BaseModel):
    """Optional overrides for pipeline inputs. Paths are relative to repo root or absolute."""

    prices_path: Optional[str] = Field(None, description="Path to prices CSV (date + ticker columns)")
    holdings_path: Optional[str] = Field(None, description="Path to holdings CSV (symbol, shares [, avg_price])")
    peak_equity: Optional[float] = Field(None, description="Peak equity for drawdown calculation")
    execution_score: float = Field(0.88, ge=0.0, le=1.0, description="Execution discipline score (0-1); ignored if execution_trades_path+plan provided")
    execution_trades_path: Optional[str] = Field(None, description="Path to trades CSV for Execution-Discipline (with plan_path)")
    execution_plan_path: Optional[str] = Field(None, description="Path to plan JSON for Execution-Discipline")
    include_guardian: bool = Field(False, description="Include Capital-Guardian guardrails in response")
    guardian_price: Optional[float] = Field(None, description="Price for guardian position size (optional)")
    guardian_atr: Optional[float] = Field(None, description="ATR for guardian stop (optional)")


class GuardianRequest(BaseModel):
    """Input for Capital-Guardian-Agent."""

    account_size: float = Field(..., gt=0)
    drawdown_pct: float = Field(0.0, ge=0.0, le=100.0)
    volatility: str = Field("normal", description="low | normal | high")
    regime: str = Field("range", description="trend | range | choppy")
    trade_type: str = Field("swing", description="scalp | swing | earnings")
    recent_losses: int = Field(0, ge=0)
    price: Optional[float] = Field(None)
    atr: Optional[float] = Field(None)


class SentimentRequest(BaseModel):
    """Input for Sentiment-Shift-Alert-Agent. Pass API keys in body or set FINNHUB_API_KEY and OPENAI_API_KEY in env."""

    symbol: str = Field(..., description="Ticker symbol")
    finnhub_key: Optional[str] = Field(None, description="Finnhub API key (or set FINNHUB_API_KEY in environment)")
    openai_key: Optional[str] = Field(None, description="OpenAI API key (or set OPENAI_API_KEY in environment)")


class InsiderReportRequest(BaseModel):
    """Input for Equity-Insider-Intelligence-Agent. Pass API keys in body or set FINNHUB_API_KEY and OPENAI_API_KEY in env."""

    symbol: str = Field(..., description="Ticker symbol")
    finnhub_key: Optional[str] = Field(None, description="Finnhub API key (or set FINNHUB_API_KEY in environment)")
    openai_key: Optional[str] = Field(None, description="OpenAI API key (or set OPENAI_API_KEY in environment)")


class PortfolioReportRequest(BaseModel):
    """Input for standalone portfolio report."""

    holdings_path: Optional[str] = Field(None, description="Path to holdings CSV")
    prices_path: Optional[str] = Field(None, description="Path to prices CSV (optional; yfinance used if missing)")


class TradeJournalRequest(BaseModel):
    """Input for Trade-Journal-Coach-Agent. Pass openai_key in body or set OPENAI_API_KEY in env."""

    openai_key: Optional[str] = Field(None, description="OpenAI API key (or set OPENAI_API_KEY in environment)")
    trades_json: Optional[str] = Field(None, description="JSON array of trades: [{date, symbol, side, qty, entry, exit, fees?}, ...]")


class BacktestRequest(BaseModel):
    """Input for running a backtest (Phase 3: agent-integrated backtesting)."""

    symbol: str = Field("XAUUSD", description="XAUUSD, EURUSD, GBPUSD, US500, or a Yahoo symbol")
    data_source: str = Field("live", description="'live' = Yahoo/Stooq OHLC; 'csv' requires csv_path; 'data_service' uses DATA_SERVICE_URL")
    csv_path: Optional[str] = Field(None, description="Explicit CSV path when data_source=csv. Sample prices are not used.")
    initial_cash: float = Field(100_000.0, gt=0, description="Starting portfolio value")
    quantity: float = Field(50.0, gt=0, description="Shares to buy (buy_and_hold strategy)")
    strategy_type: str = Field("buy_and_hold", description="Strategy: currently only 'buy_and_hold'")
    period: str = Field("1y", description="Lookback period when data_source=data_service (e.g. 1y, 6mo, 2y)")


def _resolve_path(value: Optional[str], default: Path) -> Path:
    if value is None:
        return default
    p = Path(value)
    if not p.is_absolute():
        # Allow paths relative to the repo (data/...) or the agent workspace (vendor/...).
        candidate = Path(__file__).resolve().parent / p
        if candidate.exists():
            return candidate
        p = ROOT / p
    return p


def _json_safe(value: Any) -> Any:
    """Turn numpy/NaN values into JSON-friendly objects."""
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    type_name = type(value).__name__
    if type_name == "DataFrame":
        frame = value.copy()
        frame.index = frame.index.map(str)
        return _json_safe(frame.reset_index().to_dict(orient="records"))
    if type_name == "Series":
        return {str(k): _json_safe(v) for k, v in value.to_dict().items()}
    if hasattr(value, "isoformat") and not isinstance(value, (int, float)):
        try:
            return value.isoformat()
        except Exception:
            pass
    try:
        import numpy as np
        if isinstance(value, np.floating):
            number = float(value)
            return None if math.isnan(number) or math.isinf(number) else number
        if isinstance(value, np.integer):
            return int(value)
        if isinstance(value, np.ndarray):
            return _json_safe(value.tolist())
    except Exception:
        pass
    if isinstance(value, Path):
        return str(value)
    return value


def _degraded(endpoint: str, detail: str, **extra: Any) -> dict:
    body = {
        "status": "degraded",
        "endpoint": endpoint,
        "detail": detail,
        "live_trading": False,
    }
    body.update(extra)
    return body


def _skill_context(task_context: str, agent_name: str) -> str:
    """Skill graph is optional. Missing OpenAI key or Postgres yields empty context."""
    try:
        nodes = traverse_skill_graph(task_context=task_context, agent_name=agent_name, top_k=5)
        return format_skill_context(nodes)
    except Exception as exc:
        LOG.info("Skill graph unavailable for %s: %s", agent_name, exc)
        return ""


def _performance(agent_name: str) -> dict:
    try:
        return get_verified_performance(agent_name)
    except Exception as exc:
        LOG.info("Verified performance unavailable for %s: %s", agent_name, exc)
        return {"skill_percentile": 0.5, "verified": False, "degraded": True}


@asynccontextmanager
async def _lifespan(app: FastAPI):
    """Optional scheduler and data-service probe. Both no-op on Vercel without those services."""
    scheduler = None
    if _paths.on_vercel():
        LOG.info("Vercel runtime: in-process scheduler is not started (no always-on process).")
    else:
        data_url = os.environ.get("DATA_SERVICE_URL", "")
        if data_url and "localhost" not in data_url and "127.0.0.1" not in data_url:
            try:
                health_check = load_local("data_client").health_check
                if not health_check():
                    LOG.warning("Data service not reachable at startup.")
                else:
                    LOG.info("Data service: connected")
            except Exception as exc:
                LOG.warning("Data service health check failed: %s", exc)
        try:
            scheduler_mod = load_local("scheduler")
            minutes, cron = scheduler_mod.get_scheduler_config()
            if minutes or cron:
                scheduler = scheduler_mod.start_scheduler(minutes=minutes, cron=cron)
                LOG.info("Pipeline scheduler started (minutes=%s, cron=%s)", minutes, cron)
        except Exception as exc:
            LOG.warning("Scheduler not started: %s", exc)
    yield
    if scheduler:
        scheduler.shutdown(wait=False)


app = FastAPI(
    title="QuantTradingOS API",
    description=(
        "Orchestrator pipeline (regime → portfolio → allocation → optional guardian) "
        "and a qtos-core backtest. Sentiment, insider, and trade-journal endpoints "
        "degrade to JSON when Finnhub or OpenAI keys are not set. No broker connection."
    ),
    version="0.3.0",
    lifespan=_lifespan,
)


def _unavailable(exc: Exception):
    sources = getattr(exc, "sources_tried", None) or []
    return JSONResponse(
        status_code=503,
        content={
            "status": "DATA UNAVAILABLE",
            "detail": str(exc),
            "sources_tried": sources,
            "live_trading": False,
        },
    )


@app.get("/", response_class=HTMLResponse)
def index():
    """Live gold dashboard. Renders an explicit error if every market source fails."""
    page = load_local("live_pipeline")
    try:
        payload = page.dashboard_payload(_paths.state_dir())
        return page.render_dashboard(payload)
    except Exception as exc:
        LOG.exception("Dashboard data failed")
        return page.render_dashboard(None, error=f"DATA UNAVAILABLE. {exc}")


@app.get("/api/dashboard")
def dashboard_json():
    """Same figures as the dashboard, as JSON."""
    try:
        payload = load_local("live_pipeline").dashboard_payload(_paths.state_dir())
        return _json_safe(payload)
    except Exception as exc:
        if exc.__class__.__name__ == "LiveDataUnavailable":
            return _unavailable(exc)
        LOG.exception("Dashboard JSON failed")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/health")
def health():
    """Health check. Does not call external APIs."""
    return {
        "status": "ok",
        "live_trading": False,
        "broker_connected": False,
        "runtime": "vercel" if _paths.on_vercel() else "local",
        "openai_configured": bool(os.environ.get("OPENAI_API_KEY")),
        "finnhub_configured": bool(os.environ.get("FINNHUB_API_KEY")),
        "agents": _paths.vendored_agents(),
        "prices": "live",
    }


@app.get("/regime")
def regime():
    """Market regime on live gold, for D1 plus H4, H1, and M15."""
    try:
        decision = load_local("live_pipeline").gold_regimes(_paths.state_dir())
        return _json_safe(decision)
    except Exception as exc:
        if exc.__class__.__name__ == "LiveDataUnavailable":
            return _unavailable(exc)
        LOG.exception("Regime failed")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/decision", response_model=dict)
def run_decision(body: Optional[DecisionRequest] = None):
    """
    Run the full pipeline: Regime → Portfolio → [Execution-Discipline] → Allocation → [Guardian].
    Optionally pass execution_trades_path + execution_plan_path for real discipline score; set include_guardian=True for guardian guardrails.
    """
    req = body or DecisionRequest()
    if not req.prices_path:
        try:
            result = load_local("live_pipeline").live_risk_decision(
                _paths.state_dir(),
                _paths.default_config(),
                execution_score=req.execution_score,
                include_guardian=req.include_guardian,
            )
        except Exception as exc:
            if exc.__class__.__name__ == "LiveDataUnavailable":
                return _unavailable(exc)
            LOG.exception("Live decision failed")
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        regime_performance = _performance("Market-Regime-Agent")
        sentiment_performance = _performance("Sentiment-Shift-Alert-Agent")
        insider_performance = _performance("Equity-Insider-Intelligence-Agent")
        result["verified_performance"] = {
            "regime": regime_performance,
            "sentiment": sentiment_performance,
            "insider": insider_performance,
            "total_weight": (
                regime_performance["skill_percentile"]
                + sentiment_performance["skill_percentile"]
                + insider_performance["skill_percentile"]
            ),
        }
        result["skill_context_loaded"] = False
        return _json_safe(result)

    prices_path = _resolve_path(req.prices_path, _paths.default_prices())
    holdings_path = _resolve_path(req.holdings_path, _paths.default_holdings())
    config_path = _resolve_path(None, _paths.default_config())
    state_dir = _paths.state_dir()
    exec_trades = _resolve_path(req.execution_trades_path, Path()) if req.execution_trades_path else None
    exec_plan = _resolve_path(req.execution_plan_path, _paths.default_plan()) if req.execution_plan_path else None
    if exec_trades and not exec_trades.exists():
        exec_trades = None
    if exec_plan and not exec_plan.exists():
        exec_plan = None

    if not prices_path.exists():
        raise HTTPException(status_code=400, detail=f"Prices file not found: {prices_path}")
    if not holdings_path.exists():
        raise HTTPException(status_code=400, detail=f"Holdings file not found: {holdings_path}")
    if not config_path.exists():
        raise HTTPException(status_code=500, detail=f"Config not found: {config_path}")

    run_pipeline = load_local("run").run_pipeline

    try:
        import pandas as pd
        prices_header = pd.read_csv(prices_path, nrows=0)
        symbols = [c for c in prices_header.columns if c.lower() not in ("date", "datetime")]
        if not symbols:
            symbols = ["SPY", "QQQ", "TLT"]
    except Exception:
        symbols = ["SPY", "QQQ", "TLT"]
    regime_skill_context = _skill_context(
        f"Market regime detection and classification. Current symbols: {symbols}. Task: classify current market regime.",
        "Market-Regime-Agent",
    )
    allocation_skill_context = _skill_context(
        "Capital allocation and position sizing given regime and portfolio state.",
        "Capital-Allocation-Agent",
    )
    guardian_skill_context = ""
    if req.include_guardian:
        guardian_skill_context = _skill_context(
            "Pre-trade risk evaluation, position sizing, and stop loss. Current regime and portfolio drawdown context.",
            "Capital-Guardian-Agent",
        )

    regime_performance = _performance("Market-Regime-Agent")
    sentiment_performance = _performance("Sentiment-Shift-Alert-Agent")
    insider_performance = _performance("Equity-Insider-Intelligence-Agent")
    total_weight = (
        regime_performance["skill_percentile"]
        + sentiment_performance["skill_percentile"]
        + insider_performance["skill_percentile"]
    )
    result_verified = {
        "regime": regime_performance,
        "sentiment": sentiment_performance,
        "insider": insider_performance,
        "total_weight": total_weight,
    }

    try:
        result = run_pipeline(
            prices_path=prices_path,
            holdings_path=holdings_path,
            config_path=config_path,
            state_dir=state_dir,
            peak_equity=req.peak_equity,
            execution_score=req.execution_score,
            execution_trades_path=exec_trades if (exec_trades and exec_plan) else None,
            execution_plan_path=exec_plan if (exec_trades and exec_plan) else None,
            include_guardian=req.include_guardian,
            guardian_price=req.guardian_price,
            guardian_atr=req.guardian_atr,
            regime_skill_context=regime_skill_context or None,
            allocation_skill_context=allocation_skill_context or None,
            guardian_skill_context=guardian_skill_context or None,
        )
        result["verified_performance"] = result_verified
        result["skill_context_loaded"] = bool(regime_skill_context or allocation_skill_context)
        return _json_safe(result)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/decision", response_model=dict)
def run_decision_get(
    prices_path: Optional[str] = None,
    holdings_path: Optional[str] = None,
    peak_equity: Optional[float] = None,
    execution_score: float = 0.88,
    include_guardian: bool = False,
):
    """Same as POST /decision but with query params."""
    req = DecisionRequest(
        prices_path=prices_path,
        holdings_path=holdings_path,
        peak_equity=peak_equity,
        execution_score=execution_score,
        include_guardian=include_guardian,
    )
    return run_decision(body=req)


# ---------- Backtest (Phase 3: agent-integrated backtesting) ----------


def _live_buy_and_hold(body: BacktestRequest) -> dict:
    """qtos-core buy-and-hold on live daily bars. Sample CSV is never substituted."""
    import pandas as pd

    bars = load_local("live_data").get_ohlc(body.symbol, "D1")
    data = bars.df.copy()
    data = data.loc[data.index >= pd.Timestamp("2026-01-01", tz="UTC")]
    if len(data) < 2:
        raise load_local("live_data").LiveDataUnavailable(
            f"DATA UNAVAILABLE: {body.symbol} has fewer than two daily bars in 2026",
            [bars.source],
        )
    data.attrs["symbol"] = bars.instrument
    first = float(data["close"].iloc[0])
    quantity = body.quantity
    note = None
    if quantity * first > body.initial_cash:
        quantity = max(0.001, round(body.initial_cash * 0.95 / first, 4))
        note = (
            "Requested quantity cost more than the starting cash at the first live price, "
            f"so quantity was reduced to {quantity}."
        )
    runner = load_local("backtest_runner")
    result = runner.run_backtest(
        data=data,
        symbol=bars.instrument,
        initial_cash=body.initial_cash,
        quantity=quantity,
        strategy_type=body.strategy_type,
    )
    result["data_source"] = bars.source
    result["last_bar"] = bars.last_bar
    result["symbol_used"] = bars.symbol_used
    result["window"] = "2026-01-01 to last daily bar"
    result["quantity_used"] = quantity
    result["live_trading"] = False
    if note:
        result["note"] = note
    return result


@app.post("/backtest", response_model=dict)
def run_backtest_post(body: BacktestRequest):
    """
    Buy-and-hold on live daily bars by default. An explicit csv_path is honored.
    Sample prices are not used when live data is missing.
    """
    source = (body.data_source or "live").lower()
    if source == "csv" and not body.csv_path:
        return JSONResponse(
            status_code=503,
            content={
                "status": "DATA UNAVAILABLE",
                "detail": "csv_path is required. Sample prices are not used.",
                "sources_tried": [],
                "live_trading": False,
            },
        )
    if source == "live":
        try:
            return _json_safe(_live_buy_and_hold(body))
        except Exception as exc:
            if exc.__class__.__name__ == "LiveDataUnavailable":
                return _unavailable(exc)
            LOG.exception("Live backtest failed")
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    csv_path = _resolve_path(body.csv_path, Path()) if body.csv_path else None
    if csv_path is not None and not csv_path.exists():
        raise HTTPException(status_code=400, detail=f"CSV not found: {csv_path}")
    try:
        run_backtest_from_request = load_local("backtest_runner").run_backtest_from_request
        result = run_backtest_from_request(
            csv_path=csv_path,
            symbol=body.symbol.upper(),
            data_source=source,
            initial_cash=body.initial_cash,
            quantity=body.quantity,
            strategy_type=body.strategy_type,
            period=body.period,
        )
        if csv_path is not None:
            result["data_source"] = f"file {csv_path}"
        return _json_safe(result)
    except ImportError as e:
        raise HTTPException(
            status_code=503,
            detail="Backtest requires qtos-core as sibling of orchestrator. Clone qtos-core into the workspace.",
        )
    except FileNotFoundError as e:
        if "DATA UNAVAILABLE" in str(e):
            return _unavailable(e)
        raise HTTPException(status_code=400, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logging.getLogger("orchestrator.api").exception("Backtest failed: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/backtest", response_model=dict)
def run_backtest_get(
    symbol: str = "XAUUSD",
    data_source: str = "live",
    csv_path: Optional[str] = None,
    initial_cash: float = 100_000.0,
    quantity: float = 50.0,
    strategy_type: str = "buy_and_hold",
    period: str = "1y",
):
    """Same as POST /backtest but with query params."""
    req = BacktestRequest(
        symbol=symbol,
        data_source=data_source,
        csv_path=csv_path,
        initial_cash=initial_cash,
        quantity=quantity,
        strategy_type=strategy_type,
        period=period,
    )
    return run_backtest_post(body=req)


# ---------- Agent endpoints ----------


@app.post("/execution-discipline", response_model=dict)
def run_execution_discipline(
    regime_label: str,
    trades_path: Optional[str] = None,
    plan_path: Optional[str] = None,
    trades_file: Optional[UploadFile] = File(default=None),
    plan_json: Optional[str] = None,
):
    """
    Run Execution-Discipline-Agent: evaluate trades vs plan, return compliance score and violations.
    Provide either (trades_path + plan_path) or (trades_file CSV upload + plan_json body).
    """
    import json
    import pandas as pd

    try:
        ExecutionDisciplineAgent = _loader.import_agent_attr(
            "Execution-Discipline-Agent", "src.agent", "ExecutionDisciplineAgent"
        )
    except ImportError as exc:
        return _degraded("execution-discipline", str(exc))

    if trades_path and plan_path:
        tpath = _resolve_path(trades_path, Path())
        ppath = _resolve_path(plan_path, _paths.default_plan())
        if not tpath.exists() or not ppath.exists():
            raise HTTPException(status_code=400, detail="trades_path and plan_path must exist")
        trades_df = pd.read_csv(tpath)
        plan = json.loads(ppath.read_text())
    elif trades_file and plan_json:
        try:
            content = trades_file.file.read()
            trades_df = pd.read_csv(io.BytesIO(content))
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Invalid trades CSV: {e}")
        try:
            plan = json.loads(plan_json)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Invalid plan JSON: {e}")
    else:
        raise HTTPException(status_code=400, detail="Provide (trades_path + plan_path) or (trades_file + plan_json)")

    state_dir = _paths.state_dir()
    state_dir.mkdir(parents=True, exist_ok=True)
    agent = ExecutionDisciplineAgent(memory_path=str(state_dir / "discipline_memory.json"))
    report = agent.run(trades_df, plan, regime_label)
    # Cache score so next /decision (without trades+plan) uses it
    set_cached_discipline_score = load_local("run").set_cached_discipline_score
    set_cached_discipline_score(state_dir, report.compliance_score)
    return {
        "compliance_score": report.compliance_score,
        "violations": [{"trade_index": v.trade_index, "violation_type": v.violation_type, "detail": v.detail} for v in report.violations],
        "regime_mismatch_rate": report.regime_mismatch_rate,
        "violation_summary": report.violation_summary,
        "compliance_trend": report.compliance_trend,
    }


@app.post("/guardian", response_model=dict)
def run_guardian(body: GuardianRequest):
    """Run Capital-Guardian-Agent: evaluate trade, return decision + optional stop and position size."""
    # Pass regime as "regime_label" so _run_guardian maps it; for API we already have trend/range/choppy so use a fake label that maps correctly
    label_map = {"trend": "Uptrend", "range": "Range", "choppy": "Choppy"}
    regime_label = label_map.get(body.regime.lower(), body.regime)
    try:
        _run_guardian = load_local("run")._run_guardian
    except ImportError as exc:
        return _degraded("guardian", str(exc))

    result = _run_guardian(
        total_value=body.account_size,
        drawdown_pct=body.drawdown_pct,
        regime_label=regime_label,
        volatility=body.volatility,
        trade_type=body.trade_type,
        recent_losses=body.recent_losses,
        price=body.price,
        atr=body.atr,
    )
    return _json_safe(result)


@app.post("/sentiment-alert", response_model=dict)
def run_sentiment_alert(body: SentimentRequest):
    """Run Sentiment-Shift-Alert-Agent. Degrades when Finnhub or OpenAI keys are absent."""
    finnhub_key = body.finnhub_key or os.environ.get("FINNHUB_API_KEY")
    openai_key = body.openai_key or os.environ.get("OPENAI_API_KEY")
    if not finnhub_key or not openai_key:
        return _degraded(
            "sentiment-alert",
            "Finnhub and OpenAI keys are not set. Pass finnhub_key and openai_key in the body or set FINNHUB_API_KEY and OPENAI_API_KEY. This deployment stores no secrets.",
            symbol=body.symbol,
        )
    try:
        module = _loader.load_agent_module("Sentiment-Shift-Alert-Agent", "app")
        news = module.get_company_news(body.symbol, finnhub_key)
        return _json_safe(module.infer_sentiment(openai_key, body.symbol, news))
    except Exception as exc:
        LOG.info("Sentiment alert degraded: %s", exc)
        return _degraded("sentiment-alert", str(exc), symbol=body.symbol)


@app.post("/insider-report", response_model=dict)
def run_insider_report(body: InsiderReportRequest):
    """Run Equity-Insider-Intelligence-Agent: insider + price + news, then LLM report. Returns report text."""
    finnhub_key = body.finnhub_key or os.environ.get("FINNHUB_API_KEY")
    openai_key = body.openai_key or os.environ.get("OPENAI_API_KEY")
    if not finnhub_key or not openai_key:
        return _degraded(
            "insider-report",
            "Finnhub and OpenAI keys are not set. Pass them in the body or via the environment. This deployment stores no secrets.",
            symbol=body.symbol,
        )
    try:
        import pandas as pd
        module = _loader.load_agent_module("Equity-Insider-Intelligence-Agent", "app")
        symbol = body.symbol.upper()
        insider = module.finnhub_get_insider_transactions(symbol, finnhub_key)
        news = module.finnhub_get_company_news(symbol, finnhub_key)
        price = module.get_price_snapshot(symbol)
        insider_df = pd.DataFrame(insider.get("data", [])[:50])
        news_df = pd.DataFrame(news[:20]) if news else pd.DataFrame()
        report = module.build_report_with_openai(openai_key, symbol, price, insider_df, news_df)
        return {"symbol": symbol, "report": report, "status": "ok"}
    except Exception as exc:
        LOG.info("Insider report degraded: %s", exc)
        return _degraded("insider-report", str(exc), symbol=body.symbol)


@app.post("/trade-journal", response_model=dict)
def run_trade_journal(
    body: Optional[TradeJournalRequest] = None,
    trades_file: Optional[UploadFile] = File(default=None),
    openai_key_form: Optional[str] = Form(default=None, alias="openai_key", description="OpenAI key (when using file upload)"),
):
    """
    Run Trade-Journal-Coach-Agent: compute metrics from trades CSV/JSON, then LLM coaching report.
    Pass openai_key in JSON body, or as form field when uploading trades_file, or set OPENAI_API_KEY in env.
    Provide trades_file (CSV upload) or body.trades_json (JSON array in body).
    """
    import json
    import pandas as pd
    import numpy as np

    openai_key = (body.openai_key if body else None) or openai_key_form or os.environ.get("OPENAI_API_KEY")
    trades_json = body.trades_json if body else None
    if not openai_key:
        return _degraded(
            "trade-journal",
            "OpenAI key is not set. Pass openai_key or set OPENAI_API_KEY. This deployment stores no secrets.",
        )
    try:
        journal = _loader.load_agent_module("Trade-Journal-Coach-Agent", "app")
    except ImportError as exc:
        return _degraded("trade-journal", str(exc))
    load_trades_df = journal.load_trades_df
    coach_report = journal.coach_report

    # Build payload for coach: metrics dict
    if trades_file:
        content = trades_file.file.read()
        df_raw = pd.read_csv(io.BytesIO(content))
    elif trades_json:
        try:
            data = json.loads(trades_json)
            df_raw = pd.DataFrame(data)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Invalid trades_json: {e}")
    else:
        raise HTTPException(status_code=400, detail="Provide trades_file (CSV upload) or body.trades_json (JSON array in request body)")

    df = load_trades_df(df_raw)
    n = len(df)
    if n == 0:
        raise HTTPException(status_code=400, detail="No valid trades after parsing")

    # Minimal metrics payload for coach
    wins = df[df["pnl"] > 0]
    losses = df[df["pnl"] < 0]
    payload = {
        "n_trades": n,
        "win_rate": float(len(wins) / n) if n else 0,
        "avg_win": float(wins["pnl"].mean()) if len(wins) else 0,
        "avg_loss": float(losses["pnl"].mean()) if len(losses) else 0,
        "total_pnl": float(df["pnl"].sum()),
        "profit_factor": float(wins["pnl"].sum() / abs(losses["pnl"].sum())) if len(losses) and losses["pnl"].sum() != 0 else 0,
        "expectancy": float(df["pnl"].mean()),
    }
    try:
        report = coach_report(openai_key, payload)
    except Exception as exc:
        LOG.info("Trade journal coaching degraded: %s", exc)
        return _degraded("trade-journal", str(exc), metrics=_json_safe(payload))
    return {"status": "ok", "metrics": _json_safe(payload), "coaching_report": report}


@app.post("/portfolio-report", response_model=dict)
def run_portfolio_report(body: PortfolioReportRequest):
    """Standalone portfolio analytics (Portfolio-Analyst-Agent compute_portfolio). No allocation."""
    holdings_path = _resolve_path(body.holdings_path, _paths.default_holdings())
    prices_path = _resolve_path(body.prices_path, _paths.default_prices())
    if not holdings_path.exists():
        raise HTTPException(status_code=400, detail=f"Holdings file not found: {holdings_path}")

    run_mod = load_local("run")
    load_prices = run_mod.load_prices
    prices_for_portfolio = run_mod.prices_for_portfolio
    run_portfolio = run_mod.run_portfolio

    prices_df = prices_for_portfolio(load_prices(prices_path)) if prices_path and prices_path.exists() else None
    if prices_df is None or prices_df.empty:
        # Need to fetch from holdings symbols
        import pandas as pd
        h = pd.read_csv(holdings_path)
        symbols = h["symbol"].tolist()
        try:
            fetch_prices = _loader.import_agent_attr("Portfolio-Analyst-Agent", "app", "fetch_prices")
            prices_df = fetch_prices(symbols)
        except Exception as exc:
            return _degraded(
                "portfolio-report",
                f"Price file did not cover holdings and yfinance failed: {exc}",
            )
    result = run_portfolio(holdings_path, prices_df)
    # Make JSON-serializable (holdings is a DataFrame)
    if "holdings" in result and hasattr(result["holdings"], "to_dict"):
        result = dict(result)
        result["holdings"] = result["holdings"].to_dict(orient="records")
    return _json_safe(result)
