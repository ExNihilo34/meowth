# Meowth 2.3.0: nothing important stays quiet

**How Meowth trades did not change.** The rule, the list, every limit and `config.toml` are as in 2.2.0.

## Fixed

- **"All good" could be wrong.** When Robinhood's month-end prices are incomplete Meowth rightly trades nothing, but the
  window did not say so. It now says that this month's price history is not complete, and which fund is missing.
- Offline phone approvals (Discord not connected) were shown only on the web dashboard. The window says it too.
- Old practice prices are pointed out in practice mode.
- Running the backtest changed the line endings of its report file, so git showed a change where there was none.

## New

- An order that waits for your yes says what you hold now and what this month's target is.
- The taskbar button flashes when something new needs you while you are in another program: once for each new order and
  each new kind of trouble, without sound or pop-up.

## For the next builder

- `tests/desk/test_desk_real.py` runs the window against the real engine, books, approvals and request loop (practice
  money, no network). `demo.py` is still the made-up Meowth for quick tests and pictures.
- Approval requests carry two more fields, `current_usd` and `target_usd`. They are shown only; no rule reads them.
