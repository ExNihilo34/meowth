# Meowth 2.2.0: why this one and not that one?

**How Meowth trades did not change.** `strategy.py`, the list, every limit and `config.toml` are as in 2.1.0.

## New

- **Plan > Ranking**: every candidate of this month, best first, with its score, the share of the pot it gets, and the
  reason in words: picked, below its average (its share stays in cash), same bet as a higher-ranked fund, a limit of
  yours that is used up, or ranked below the last place. The four returns behind the score are shown as well.
- Search the ranking by symbol or by reason, sort it by any column, save it as CSV.
- Symbols that could not be ranked, because their price history is missing or too short, are named.

## Fixed

- **A command could be carried out and still be reported as failed.** The running Meowth wrote its answer file in place
  while the asking side was already reading and deleting it; on Windows that could end in "access denied" (2 of 587
  tries in a stress test), after the plan, sale or rebalance had been done. The answer now appears in one piece, and
  trouble with deleting it is no longer an error. Answers nobody fetched are removed after an hour.

## For the next builder

- `meowth/ranking.py` only explains; it is reachable from the plan preview alone. `tests/unit/test_ranking.py` compares
  its weights with `strategy.py` on 4,500 made-up markets with random caps, families and gaps. If you change the rule,
  that test fails until the explanation follows.
- If the explanation fails for any reason, the plan is still shown, without a ranking.
