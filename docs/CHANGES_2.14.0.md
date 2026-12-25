# Meowth 2.14.0: moved-in shares are safe even when their file is lost

**Which funds and companies Meowth picks did not change**, nor any limit or `config.toml`. These are the fixes from a
third independent review.

## Fixed

- **Shares you moved into the account could be sold when `data/adopted_symbols.json` was damaged, emptied or deleted.**
  Meowth took that for "nothing was moved in". Now its own books are the second witness: such shares are kept, and the
  file is written again from the books. This fault is older than 2.10.0, which only covered a file that was busy.
- When that file cannot be written for a moment, there is no alarm and no pause in buying any more. If it lasts longer
  than an hour, the message names the file.
- Moved-in shares that wait for a price keep their three days of grace when a booking fails.
- **Report for Claude**: amounts written as "USD" or "dollars", share counts, short sign-in codes, account numbers with
  letters and phone numbers are hidden too. A very long log line can no longer hold up the window.
- "Since you last looked" shows the right day when two visits tell the same story, and tells nothing while a price is
  missing: a holding would be counted at its cost, and the next visit would show a gain that never was.
- A request that Meowth sees too late is answered with "nothing was done". The Plan page says to ask again.
- The installer checks that it really put the old version back.
