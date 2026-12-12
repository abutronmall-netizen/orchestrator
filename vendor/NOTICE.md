# Vendored QuantTradingOS agents

These trees are copied into this repository so the orchestrator can run as a
single Vercel project. They are not modified except that `__pycache__`, `.git`,
and `.DS_Store` were omitted. Each directory keeps its upstream README.

Import style in the orchestrator is path-based (`src.agent`, `app`, `agent`,
`backtesting`, `qtos_core`), so the checkouts are vendored as source trees
rather than installed as pip packages.

| Directory | Upstream | Commit | License |
| --- | --- | --- | --- |
| Market-Regime-Agent | https://github.com/QuantTradingOS/Market-Regime-Agent | `4e304f1e72f84bf39deb9eb6f160f3c086b00e20` | No license file in upstream |
| Portfolio-Analyst-Agent | https://github.com/QuantTradingOS/Portfolio-Analyst-Agent | `d1c5f0a1bf1ee2cce177f184d2427660036486d8` | No license file in upstream |
| Capital-Allocation-Agent | https://github.com/QuantTradingOS/Capital-Allocation-Agent | `ebf9411c2c34ed731cdc955bbe0210a39d28533d` | No license file in upstream |
| Capital-Guardian-Agent | https://github.com/QuantTradingOS/Capital-Guardian-Agent | `ac83c5c8a302bda07a781ba4c37e3eb8d91dc61b` | No license file in upstream |
| Execution-Discipline-Agent | https://github.com/QuantTradingOS/Execution-Discipline-Agent | `2dc27496739a13261112df57642000171ab1355e` | No license file in upstream |
| qtos-core | https://github.com/QuantTradingOS/qtos-core | `2623a7a0b590df7ba67f6ca6f22323c64c6c71d4` | MIT, declared in `pyproject.toml` (`license = { text = "MIT" }`). No separate LICENSE file upstream. |
| Sentiment-Shift-Alert-Agent | https://github.com/QuantTradingOS/Sentiment-Shift-Alert-Agent | `1953a62616613869796a55ecae5950911bdc9913` | No license file in upstream |
| Equity-Insider-Intelligence-Agent | https://github.com/QuantTradingOS/Equity-Insider-Intelligence-Agent | `1691646f11b55fa7279472d0316727de2d95b01b` | No license file in upstream |
| Trade-Journal-Coach-Agent | https://github.com/QuantTradingOS/Trade-Journal-Coach-Agent | `323ce1a35dd48d710482dd65f16c120ac970e806` | No license file in upstream |

Copyright remains with the QuantTradingOS authors. Streamlit UIs in those
repositories are not served here. This deployment does not connect to a broker
and does not enable live trading (`QTOS_LIVE_TRADING_ENABLED` is unset).
qtos-core's `LiveBrokerAdapter` is a placeholder and is not used by `/backtest`.
