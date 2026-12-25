# Meowth 2.1.0: how has it done?

**How Meowth trades did not change.** The rule, the list, every limit and `config.toml` are as in 2.0.0.

## New

- **Performance** page: growth of the account next to the S&P 500, the difference, the worst fall of both, and growth
  by month. Money you add or take out is left out of the growth, for both lines in the same way. The page says plainly
  when the time is too short to judge, and shows no yearly rate before a full year.
- **Holdings**: choose a row to see since when it is held, its own trades, what its sales brought in and its dividends.
- All trades can be saved as CSV from the Performance page.
- The chat budget moved to the bottom of the **Money** page; the separate Fleet chat page is gone. A window that was
  last closed on Fleet chat opens on Money.

## Fixed

- The chart put a day's value on the wrong date for snapshots taken in the evening (it used the date in London).
- Gains and losses lost their colour in the chosen row of a table.

## For the next builder

- `GET /api/entries` (read only, same token as the rest) gives the newest 5,000 real entries of the books.
- `meowth/desk/record.py` holds the arithmetic. Growth is time-weighted by day; money that moved counts for half of
  that day. A gap in the S&P 500 line ends the comparison instead of being filled in.
- A 2.1.0 window that talks to an older Meowth still works; those two places say what they need.
