# Meowth 1.9.1 (2026-11-25): shares moved in from outside

Asked for by the owner on 2026-11-25: "integrate the assets into meowth's trading list and allow meowth to trade
the assets if optimal on his own", after he moved 13 funds (about 2,890 USD, as shares) into Meowth's account.
Under 1.9.0 those shares were not on the list, were not part of the pot, and raised NEEDS_ATTENTION (no new buys).

## What changed

1. `adopt_transfers` (config.toml, default false). When true, `check_books` takes shares of an ALLOW-LISTED symbol
   into the books when Robinhood shows more of them than the ledger does. They are booked as a deposit of their
   value at the current price followed by a buy at that price, so cash is unchanged and the pot grows by their
   value. Guards: only while no order is open (a fill Meowth has not seen yet is never mistaken for a transfer);
   never for a symbol off the list; never when Robinhood shows FEWER shares than the books (still NEEDS_ATTENTION).
   The cost basis is the price at the moment of adoption, not what the owner once paid, so Meowth's "lifetime
   income" for these funds starts from that day. Robinhood's own tax records are unaffected.
2. `optional_funds` (config.toml). A fund on this list that does not yet have 13 complete months of prices is left
   out of the month's ranking instead of stopping the rebalance. Left out means: not bought, and sold if held.
   `doctor --broker` accepts such a fund being short.

## The settings shipped with it (config_v1.9.1_preset2_with_transferred_funds.toml)

The live 1.9.0 preset 2, plus: allowlist + IYK BAI IFRA JTEK NVPS ZAP ACHP KCHP NGIF HEAL PBPH TNGY BOTZ
(56 funds + 908 companies); adopt_transfers = true; optional_funds = NVPS ACHP KCHP NGIF PBPH; the chip funds
NVPS ACHP KCHP joined to the SMH/SOXL family (one chip bet at a time). None of the 13 is leveraged, inverse or crypto.

## What it means in practice

The rule is unchanged: it holds its 5 strongest picks that are above their 10-month average. A transferred fund is
kept only if it is one of those; otherwise it is sold at the next rebalance and the money goes to the picks.
NVPS, ACHP, KCHP and NGIF are less than 13 months old and cannot be ranked, so they are sold at the next rebalance.
These 13 funds were not part of any backtest.

Tests: tests/unit/test_v191_adopted_transfers.py (9). Whole suite: 1431 passed, 1 failed (the same Discord
settings test that fails on 1.7.3 in the build environment), 4 skipped.
