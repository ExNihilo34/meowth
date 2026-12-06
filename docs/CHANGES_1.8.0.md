# Meowth 1.8.0 - what changed

Built 2026-11-25 by Claude on the owner's words "all of them, as well as the capability to trade individual
stocks" (bonds and gold, sector funds, international funds, Bitcoin funds and inverse ones, 2x and 3x funds, and
single stocks). Base: 1.7.3 (which was built on 2026-11-24 but never installed; live was 1.7.2). So 1.8.0 also
brings 1.7.3's one rule: no readable buying power = no orders at all.

## The change
- `meowth/strategy.py`: new `wide_targets`. Same ranking (average of the 1, 3, 6 and 12-month returns) and same
  trend filter (held only above the `sma_months` average) as before. New: it walks down the whole ranking and
  hands out the pot in slots of `1/top_n`, where a group cap can make a piece smaller, and only the strongest
  member of a "family" (an index fund and its 2x and 3x versions) is held. `momentum_trend_targets` is untouched,
  and with no group set `wide_targets` gives the same answer (tested month by month on 22 years of prices).
- `meowth/config.py`: new settings `leveraged`, `inverse`, `crypto`, `stocks` (lists of allow-list symbols),
  `max_leveraged_weight`, `max_inverse_weight`, `max_crypto_weight`, `max_stocks_weight`, `max_weight_per_stock`
  and `families`. Defaults: lists empty, caps 0.0, so a config.toml without them behaves exactly as on 1.7.
- `meowth/engine.py`: `target_weights` uses `wide_targets` when a group or family is set.
- `meowth/partner_side.py`: the desk text names the real number of funds.
- The caps and lists are the owner's alone: Meowth's own partner layer can still only choose top_n, sma_months,
  core_weight and size_scale, never the allow-list, the groups or the caps.
- No margin, as before: Meowth counts only the cash-only buying power.

## Not changed
Order limits, approvals, the STOP switch, the live gate, the monthly schedule, extended hours, split orders.
`python -m meowth.backtest` still replays only the ten bundled funds; the wide backtest is in
`docs/research_1.8.0` (it needs prices that are not bundled).

## Things to know
- Live, the signal uses Robinhood's monthly closes adjusted for splits but not for dividends (as on 1.7). The
  backtest counts dividends. For ranking this makes little difference.
- Meowth still refuses to rebalance at all if ANY symbol on the allow-list lacks 13 whole months of history. With
  93 symbols that is more likely to happen (a renamed or delisted ticker). It fails safe (no order) and says which
  symbol; remove that symbol from config.toml.
- Outside regular hours Meowth places whole-share limit orders; 2x/3x and Bitcoin funds can have wide spreads then.

## Files
`meowth/strategy.py`, `meowth/config.py`, `meowth/engine.py`, `meowth/partner_side.py`, `meowth/__init__.py`,
`tests/unit/test_v180_wide_list.py` (new, 21 cases), `USER_GUIDE.txt`, `README.md`, `home_template/CURRENT`,
`docs/research_1.8.0/` (new).

## Tests
Unit and acceptance: 1409 passed, 1 failed (`test_from_settings_reads_the_agents_channel`, which fails the same
way on untouched 1.7.3 in the build environment). Held-out: 820 passed.

## Rollback
Run `_claude_rollback_meowth_v180.bat` in the home folder (old config.toml back, CURRENT back to Meowth_v1.7.2).
