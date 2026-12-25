# Meowth 2.0.0: a new desktop window

The window was rebuilt from the ground up as a native Qt program. **How Meowth trades did not change**: the monthly
rule, the list, every limit, the Event guard and `config.toml` are as in 1.11.0.

## New

- **The first line answers "is everything all right?"** Everything that needs you is listed under it, most urgent
  first, each with its one button. New there: the Robinhood sign-in is announced 48 hours before it runs out, and
  the notes Meowth keeps (`notices`) are shown; the old window never showed them.
- **Plan** page: what a rebalance would do right now, with the reason for every order. It only asks.
- **Reports** page: money in, money out and income for any days you choose, in your own time zone.
- **Holdings and Activity** sort, search, keep your place through every refresh and save to CSV for Excel.
- The chart has dates, dollar marks, a dashed line for the S&P 500, and reads single days with the mouse or arrow keys.
- Text from 90% to 150%, keyboard for everything, and the window remembers its size, page and text size
  (`data/window.json`).

## Fixed

- The "books and broker do not agree" message showed as a raw program list. It is now plain sentences.
- Long log entries were cut at 300 characters. The whole text can be read.
- News "Check now" forgot which funds you hold, so "you hold" marks could vanish.
- The Money page rounded a saved share to steps of 5% and did not notice when the saved values changed.
- When Meowth did not answer a button press, the window said "not running". It now says the outcome is uncertain and
  to look before repeating.
- When Meowth stops, the last figures stay, marked with their time, and buttons that cannot work are switched off.
- A fresh clone of the repository lacked the bundled price history (`meowth/data/monthly_closes.csv`), because an
  ignore rule for private data also matched it. About 70 tests failed in such a clone.
- Checksums differed on PCs where git changes line endings (`.gitattributes` settles that).

## For the next builder

- `meowth/desk/`: `model.py` (what is said; no Qt), `theme.py`, `widgets.py`, `pages.py`, `app.py` (threads, actions).
- The classic window (`meowth/window.py`) still ships. It opens when PySide6 is missing or the new one fails to start.
- `tools/build_release.py` makes the install package from a commit; `tools/release_tool.py` replaces the per-version
  helper. Install and rollback files are now the same for every version.
- `python tests/desk/demo.py serve <empty folder>` runs a made-up Meowth to try the window by hand.
