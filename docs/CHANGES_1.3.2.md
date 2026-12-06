# Meowth 1.3.2 - what changed

Built 2026-11-19 in a Claude chat at the owner's request ("go on all open problems"), right after 1.3.1 made
the Robinhood sign-in work and the first real connection check could run.

## The fix (reading Robinhood's buying power; nothing else)
- **What the first real check showed.** Six of the seven read-only checks passed. `get_portfolio` failed with
  "buying_power is not a usable number".
- **Cause.** Meowth expected `buying_power` to be a number. The real service sends an object:
  `{"buying_power": "..", "unleveraged_buying_power": "..", "display_currency": ".."}`.
- **Change.** `meowth/broker.py`, `parse_buying_power`: an object is read too. Meowth never borrows, so it takes
  the unleveraged (cash-only) figure and never more than the plain one (the lower of the two). If either figure
  is present but unreadable, the answer is refused as before; nothing is guessed. Crypto buying power is never
  used.
- **Tests.** `tests/unit/test_v132_buying_power.py` (16 cases). Older shapes still work.
- **Checked against the real service** (read-only, 2026-11-19): all seven broker checks pass with this version.

## Files
- `meowth/broker.py`, `meowth/__init__.py` (version), `home_template/CURRENT`, `README.md`, `USER_GUIDE.txt`
  (version lines), `tests/unit/test_v132_buying_power.py` (new), this file, `docs/RELEASE_MANIFEST.json`.

## Still true
Practice mode. Live trading needs the owner's own steps (USER_GUIDE.txt section 7: LIVE_OK file,
mode = "live"), and placing a real order has never been exercised: the first live month should be watched.
