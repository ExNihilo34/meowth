# Meowth 1.9.0: the long stock list

Based on 1.8.0. Asked for by the owner on 2026-11-25 ("go with 1000").

- `HistorySource` takes `optional` (the `stocks` list) and `min_optional_price`. An optional symbol with
  incomplete months or a last close under the floor is left out of the month's table instead of raising.
  More than 15% left out (and more than 5) raises `PriceError`: no rebalance. Funds are as strict as before.
- New config key `min_stock_price` (default 5.0). New `Config.fund_symbols()`.
- `QuoteSource` standing list = funds + benchmark. A symbol quoted by name joins the standing list.
- `MarketData.monthly_closes` batches 50 symbols per request (`HISTORY_BATCH`).
- `doctor --broker` checks quotes and whole history for the funds, and for companies requires 85% usable.
- The partner desk gets the fund list and the number of companies, not 900 names.
- The stock list is a snapshot from Robinhood's scanner (Russell 1000 members, price 5 dollars or more,
  30-day average traded value 10 million dollars a day or more, one share class per company): 908 names.

Research: docs/research_1.9.0/.
