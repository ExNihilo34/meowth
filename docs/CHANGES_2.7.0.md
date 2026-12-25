# Meowth 2.7.0: one month on one page

**The rule Meowth trades by did not change.** The list, every limit and `config.toml` are as in 2.6.0.

## New

- **Reports > Monthly statement**: the value at both ends of the month, deposits, withdrawals, the gain or loss, gains
  taken on sales, the largest fall on the way, fees, the comparison with the S&P 500 and every trade.
- **Save as PDF** writes the same page on US Letter paper to a place you choose. Nothing is sent anywhere.
- It works from the last figures seen when Meowth is off, and it says "so far" for a month that has not ended and
  "Practice money" when no real order was placed.

## Fixed

- **A command from the command line or the Plan page could be thrown away unread.** Windows sometimes refuses the first
  read of a new file for a few milliseconds; Meowth then deleted the request, and the asker only heard "no answer".
  Nothing was ever traded by mistake, but a sell you asked for might not have been started. In a stress test about
  4 of 100 first reads were refused. A request is now read again, and never deleted before it was read. This fault
  is older than 2.0.0.

## Good to know

- Meowth cannot tell a dividend from a deposit, so dividends count as deposits on the statement, and it says so. For
  taxes, use the documents Robinhood sends.
