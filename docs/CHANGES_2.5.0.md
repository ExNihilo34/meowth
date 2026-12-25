# Meowth 2.5.0: what an independent review found

**How Meowth trades did not change.** The rule, the list, every limit and `config.toml` are as in 2.4.0. A second reader
went through everything that changed from 1.11.0 to 2.3.0, found no change to trading, and found the faults below.

## Fixed in the window

- **Performance could show a large loss that never happened.** A daily snapshot carries the time its round began. Money
  booked earlier in that same round is dated seconds later, so the page took it off a second time the next day. This hit
  the first day of every new practice account. The page now tells the two cases apart by the size of the jump.
- **"Meowth is not running" was shown when it ran** but answered with an error or took longer than 4 seconds. The window
  now says that Meowth runs and gave no figures, and offers no Start button.
- One failed request no longer makes the window say that the running Meowth is "older".
- CSV files: dates are dates, a buy has no "gain on sale" of 0, and "too new" is written as words instead of -99.
- With 5,000 entries or more the page starts at the oldest entry it has, instead of counting old deposits as growth.
- The page says that dividends are left out of the growth, because Meowth cannot tell them from deposits.

## Fixed in the install and rollback files

- **"Installed and running" could be said of a version that had failed to start.** The check now asks for a start that
  finished after the switch, a live process, and a heartbeat and a dashboard of that same process.
- If the version before does not come back after a failed update, the file says that Meowth is off and what to do. It used
  to say "running again" without looking.
- A start that failed and still waits for a key is ended first, so that it cannot block the next start.
- Running the installer again after an interruption says whether the new version really runs.
- When Meowth does not stop in time, the version before is still checked against Robinhood (read-only), so that it may
  invest again after its next start.
- A half-finished unpacking is repaired by running the installer again.
