# 📓 Trade Journal Coach Agent

An AI-powered trading journal analyzer that turns your trade history into **performance metrics + coaching insights**.

Upload a trades CSV and receive:
- Win rate, profit factor, expectancy
- Drawdown + equity curve
- Breakdowns by symbol, weekday, hour
- Biggest winners/losers
- AI-generated coaching report and process checklist

> ⚠️ Educational only — not financial advice.

---

## ✨ Features
- CSV upload or manual paste
- Automatic PnL calculation for LONG/SHORT
- Performance + risk metrics (profit factor, drawdown, expectancy)
- Behavioral coaching narrative (LLM)
- Optional report history saved locally (`journal_memory.json`)

---

## 📄 CSV Format

Required columns:

- `date` (timestamp or date)
- `symbol`
- `side` (LONG/SHORT or BUY/SELL)
- `qty`
- `entry`
- `exit`

Optional:
- `fees`

Example:

```csv
date,symbol,side,qty,entry,exit,fees
2026-01-02 10:12:00,AAPL,LONG,50,188.20,189.10,1.00
