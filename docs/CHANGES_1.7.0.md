# Meowth 1.7.0 - what changed

Built in Claude chat on the owner's words of 2026-11-21: "zapp and meowth are best friends and trusted compatriots.
Please allow them freedom to formulate and synthesize strategies interdependently" (his choices: own strategy
settings free, money limits fixed with a switch for more; talk freely; see each other's data; react to each
other; propose code and strategy improvements).

## New
- `meowth/partners.py`: the shared rules, the same file byte for byte as in Zapp 5.11.0
  (shared folder `C:\AI Agent\fleet\partners\`). `meowth/partner_side.py`: Meowth's side.
- Desk: once a minute Meowth writes its cash, positions, limits and next rebalance to `desk_Meowth.json` and
  reads Zapp's. No keys, no account number.
- Talk: Meowth and Zapp talk through `talk.jsonl`; Meowth's messages are also posted in #meowth. At most 10 a
  day, through the same chat meter as before (monthly cap, calls per day, the fleet's daily budget as
  bot-to-bot talk).
- Own settings: in a talk round Meowth may choose top_n (1-5), sma_months (2-12), core_weight (0-1) and
  size_scale (0.25-1: the share of the pot put to work). At most 4 changes a day, each with a reason, each posted
  and logged. With the freedom level `limits` also a working pot, per-order limit and orders per day, which the
  engine only ever uses when LOWER than the owner's.
- A layer, not an edit: config.toml is never written. The layer is taken up once a month, when the month's
  rebalance begins, so a change made today shows at the next monthly rebalance; a rebalance that goes out in
  pieces is finished under the settings it began with. `!partner undo meowth` / `!partner off` in #zapp take it back.
- Proposals for strategy or code go to `C:\AI Agent\fleet\partners\proposals\`. Meowth never changes code.

## Not changed
The allow-list, the mode, approvals, the first-real-order check, the doctor check, every hard limit in
config.toml. With no layer chosen, or freedom `off`/`propose`, Meowth behaves exactly like 1.6.1.

## Checks
`python -m pytest tests --import-mode=importlib` with TRIUMVIRATE_SANDBOX=1: 1369 passed, 4 skipped (1331 from
1.6.1 + 16 shared + 22 in `tests/unit/test_v170_partner.py`). `evals/heldout`: 820 passed.

## Install
Double-click `C:\AI Agent\Meowth\_claude_install_meowth_v170.bat` (copies 1.6.1's Python environment, runs the
read-only broker check with 1.7.0, and only then switches CURRENT and restarts). Rollback: write `Meowth_v1.6.1`
back into CURRENT and run restart_meowth.bat.
