# Progress

Latest checkpoint first.

## 2.16.0 (run 19): the fixed share in the S&P 500

- Done: a table on Performance > Long history (`history.shares`), worked out with the other settings on the worker thread.
- Tested: every figure against `run_backtest`; both tables cut the time at the same month.

## 2.15.2 (run 18): the candidate, replaces 2.15.1

- 2.15.1 answered requests of any age and so left answer files behind; one older check failed. Undone here.
- Next: the final review from a clean checkout of this commit.

## 2.15.1 (run 17): the fourth independent review

- Done: its five findings and the small ones. It found no path to a wrong order.
- Next: the final review from a clean checkout of this commit.

## 2.15.0 (run 16): what a fall would cost

- Done: a card on Holdings (`model.falls`); the smallest window grows with the text size; Holdings scrolls.
- Tested: the arithmetic, the 2007 to 2009 figure against the history that ships, every page at the smallest window.

## 2.14.0 (run 15): the third independent review

- Done: all 8 findings. `adopted.in_books` makes the books the second witness for moved-in shares.
- Tested: missing, empty, cut and zeroed notes file; a file that cannot be written; late requests; private text in the report.
- Known and older: if a moved-in share's fill were refused after its deposit was booked, the next check completes it.

## 2.13.0 (run 14): the rule with other settings

- Done: Performance > Long history replays the rule with 20 settings on a worker thread, split into an earlier and a later half.
- Found: until June 2015 all 20 were ahead of the S&P 500; since then all 20 were behind, with smaller worst falls. The rule was not changed.
- Tested: the figures are real replays; the words count the rows; a failure leaves the rest of the page.

## 2.12.0 (run 13): the yearly statement

- Done: Reports > Statements offers months and whole years (`statement.periods`, `make("2026", ...)`).
- Tested: a year agrees with its months and joins the year before; books that no longer reach back.

## 2.11.0 (run 12): since you last looked

- Done: a card on Overview, `meowth/desk/visit.py`; the note is kept in `data/window.json`.
- Tested: deposits, withdrawals, moved-in shares, practice against live, damaged notes, window not in front.

## 2.10.0 (run 11): findings of the second independent review

- Done: all eight findings, each confirmed in the code first. The one about moved-in shares touches `engine.py`: the
  note in adopted_symbols.json is now written before the shares are booked.
- Tested: every finding has its own test (`tests/unit/test_v2100_review_fixes.py`, `tests/desk`).

## 2.9.0 (run 10): the report for Claude

- Done: More > Report for Claude; private parts are taken out in `meowth/desk/case.py` (`clean`).
- Tested: 17 kinds of private text, useful text that must stay, no secret file is opened, copied only on request.

## 2.8.0 (run 9): a busy file is not an empty file

- Done: the saved sign-in, the adopted symbols and all small status files survive a read Windows refuses for a moment.
- Tested: refused once and refused for good, for each of these files.

## 2.7.0 (run 8): the monthly statement

- Done: Reports > Monthly statement: one month on one page, saved as a PDF on request.
- Fixed: a command could be deleted unread when Windows refused the first read of its file (older than 2.0.0).
- Tested: the page closes from first value to last; practice, open and empty months; many trades; hostile symbol names.

## 2.6.0 (run 7): every page readable at every size

- Done: nothing cut off on News and Activity; rows stay short enough to read on a very wide window; clearer install words.
- Tested: every page at 760 x 520, 1180 x 760, 1366 x 768 with 150% text and 3440 x 1440, by a test and by eye;
  install, rollback, a version that cannot start, a damaged file and a damaged package in a made-up home.

## 2.5.0 (run 6): fixes from an independent review

- Done: 2 serious and 10 smaller faults in the window and the install files; see docs/CHANGES_2.5.0.md.
- Tested: a deposit in the round of a snapshot; failed, dead and old starts.

## 2.4.0 (run 5): the long history

- Done: a replay of the plain rule since 2004 on the Performance page; exact market growth on days with a deposit.
- Tested: the page equals the backtest report for every index-core choice; years multiply to the whole; no settings touched.

## 2.3.0 (run 4): nothing important stays quiet

- Done: price-history and phone trouble in the "needs you" list, fuller approvals, taskbar call for new things.
- Tested: the window against the real engine from plan to approval to holding; pause and halt; settings file untouched.

## 2.2.0 (run 3): the ranking in words

- Done: `meowth/ranking.py`, a Ranking view on the Plan page with search and CSV.
- Tested: weights equal to the trading rule on 4,500 made-up markets; a failing explanation does not cost the plan.

## 2.1.0 (run 2): performance and trade history

- Done: Performance page, trade history of each holding, chat budget moved to Money, chart dates in local time.
- Tested: hand-worked sums for growth, deposits and falls; the real books; an older Meowth behind a newer window.
- Rehearsed for 2.0.0 on a made-up home: cancel, install, install again, roll back, and a damaged package (refused).

## 2.0.0 (run 1): a new desktop window

- Done: native Qt window in `meowth/desk/` with nine pages; classic window kept as the fallback; install, rollback and
  package tools that work for every version; the public clone is complete again.
- Tested: 90 window tests against a made-up Meowth, plus the unit, acceptance and held-out suites; pictures of every
  page at 760 x 520, 1180 x 760, 1366 x 768 with 150% text, and 3440 x 1440.
- Known limits: the window needs PySide6 6.12.1; the installer has to be run by the owner.
- Next: rehearse install and rollback on a made-up home folder.
