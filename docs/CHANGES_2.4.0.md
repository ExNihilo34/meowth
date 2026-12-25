# Meowth 2.4.0: what to expect over many years

**How Meowth trades did not change.** The rule, the list, every limit and `config.toml` are as in 2.3.0.

## New

- **Performance > Long history** replays the plain rule on ten index funds from January 2004 with the price history that
  ships with Meowth: what $100 became, growth a year, the worst fall, how often the rule was ahead after five years,
  and every calendar year next to the S&P 500. It works while Meowth is off.
- Four buttons show the same replay with 0, 25, 50 or 75% always in the S&P 500. They change the picture only; your own
  `core_weight` is named next to it and stays as it is.
- The page says what the replay is not: it is not your account, it leaves out taxes, it cannot show falls inside a
  month, and it promises nothing.

## Fixed

- **Performance, S&P 500 line**: the comparison buys its units at the price of the next daily snapshot, but the page
  counted a deposit as if half of it had been in the market that day. After a large deposit the market's growth for
  that day came out too small. It is now exact, and for Meowth's own line money counts for the time it was there.
- Charts over more than two years show month and year under the line.

## For the next builder

- `backtest.run_backtest(path=[])` fills the list with every month's values; `meowth/desk/history.py` puts them in words.
  The tests hold the page equal to the backtest report.
