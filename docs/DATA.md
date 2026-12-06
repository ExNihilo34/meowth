# Bundled price history (part of the contract)

`meowth/data/monthly_closes.csv` ships with the agent and is the only data the backtest and the offline CLI use.

- First column `date` (YYYY-MM-DD, the last trading day of each month), then one column per symbol:
  SPY, QQQ, IWM, EFA, EEM, TLT, IEF, GLD, DBC, VNQ, SHY. January 2003 to October 2026.
- Values are month-end closing prices adjusted for splits and dividends. An empty cell means the fund did not
  exist yet (GLD starts Nov 2004, VNQ Sep 2004, DBC Feb 2006).
- SHY (1-3 year Treasuries) is the stand-in for cash in the backtest and is not tradable by the engine.
- `python -m meowth.backtest` must read only this file, apply `momentum_trend_targets` to the ten allow-listed
  funds each month using closes up to and including that month, hold the resulting weights during the FOLLOWING
  month (cash earns SHY's return), charge 5 basis points per dollar traded, and write `backtest_report.json`
  in the current working directory with top-level numeric keys: cagr, max_drawdown (a negative fraction),
  sharpe (annualised, monthly returns in excess of SHY), benchmark_cagr (buy-and-hold SPY over the same
  months), months, final_value (of 1.0 invested).
- In practice mode without a broker connection, the CLI uses this file for month-end closes and the last row
  as the quote for each symbol.
