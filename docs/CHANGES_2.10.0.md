# Meowth 2.10.0: findings of a second independent review

**The rule Meowth trades by did not change.** The list, every limit and `config.toml` are as in 2.9.0.

## Fixed

- **Shares you move into the account could be sold by mistake.** A holding from outside your list is noted in
  `data/adopted_symbols.json`. If Windows refused that file at the wrong moment, the shares were booked without their
  note, and the next rebalance would have sold them. Now the note is written first; without it nothing is booked and
  the next check tries again. If the file cannot be read while a plan is made, no plan is made until it can.
- **A command could be reported as "nothing was requested" although Meowth was carrying it out.** Meowth now says that
  it is still working on it and that you must not ask again.
- **A deposit could show as profit for about a minute** on Performance and in the monthly statement, when the daily
  values arrived but the list of deposits did not. The two are now only shown together.
- **Statements for months the books no longer reach** (after 5,000 entries) say so and give no figures.
- One failed request no longer makes the window call the running Meowth "older".
- The app registration next to the Robinhood sign-in is kept even when the very first save meets a busy file.
- Growth is no longer overstated when much of the money is withdrawn right after a gain.
- **Installer and rollback**: when an update is undone, "is running again" is said only after the old version has really
  reported. The rollback checks that the switch was written before it restarts anything.
- Long history says that money out of the market earns what short government bonds paid.
