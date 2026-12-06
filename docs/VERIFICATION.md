# Verification record: Meowth v1.0.0 (Stage 4, with the Stage 5 re-run)

Run id: chat-20261109-meowth-1.0.0. Orchestrator seat. All runs in the workspace (Linux, Python 3.13.18,
pytest 9.2.0) under Triumvirate's sandbox conditions: clean environment, DRY_RUN=1, TRIUMVIRATE_SANDBOX=1,
network guard in BLOCK mode (side-effect tier 2), sentinel .env, `--import-mode=importlib -p no:cacheprovider`.

## Locks
- Contract and both test suites were locked by sha256 before any code was checked (docs/TEST_LOCK.json).
  They were re-hashed before every verification run: unchanged every time. Oracle fixes used: 0 of 1.

## Timeline
| When | What | Result |
|---|---|---|
| After Stage 1 (first build; the Builder had not seen even the visible tests) | Visible acceptance suite | 271 of 271 cases passed. Builder self-fix rounds used: 0 of 2 |
| Same build, hidden suite (private run) | 520 cases | 518 passed, 2 failed (both requirement R15, approvals) |
| After Stage 3 round 1 (25 review findings) | Visible 544, hidden 520 | Visible all passed; hidden still 518 of 520 |
| Stage 4 debug, hypothesis 1 of 3 | The two failures were described to the Builder as behaviour only (no test code): H1 approvals must be stamped with the engine's own clock; H2 an approval consumed elsewhere must release nothing | Fixed together with Stage 3 round 2 |
| Stage 4, trial 1 and trial 2 | Visible 592 + hidden 520 = 1,112 cases | 1,112 passed, twice. 0 network attempts recorded |
| After the final-review fixes (K1, K3, K4) | Visible 605 + hidden 520 = 1,125 cases | 1,125 passed, twice. 0 network attempts recorded |

Debug hypotheses used: 1 of 3. Review rounds used: 2 of 2. Final review rounds used: 2 of 2.

## Backtest (requirement R-BT-1), `python -m meowth.backtest`, bundled month-end prices, network blocked
| Metric | Result | Target | Met |
|---|---|---|---|
| cagr | 0.1155 | >= 0.05 | yes |
| max_drawdown | -0.1700 | >= -0.35 | yes |
| sharpe | 0.840 | >= 0.4 | yes |
| benchmark_cagr (hold SPY) | 0.1069 | none | |
| months | 273 | none | |

The numbers were identical after every change (the strategy code was never touched after Stage 1).
Caution: this backtest uses month-end values, so its worst drop (-17%) is milder than the daily-price research
figure (-25%, docs/STRATEGY_RESEARCH.md). The research figures are the more honest ones.

## Orchestrator's own smoke tests (not part of the suites)
- Fresh practice home: `doctor` all ok; `status`, `rebalance` (three approval requests), `run` (heartbeat,
  dashboard on 127.0.0.1, second copy refused), approve through the dashboard API, polite shutdown.
- Dashboard rendered in headless Chrome at desktop and phone widths: no console errors, no outside requests.

## Not verified here (must be proven on the owner's PC)
- Windows 11 and Python 3.15: `setup_and_test.bat` on the PC is the proof.
- The three .bat launchers (read line by line, never executed).
- The live Robinhood connector, the Discord adapter, reconnect after a lost connection: never run against the
  real services. `doctor --broker` (read-only) and the README's shake-down checklist cover the first live run.

## Release packaging check (Stage 6)
- The release tree was rehearsed the way `setup_and_test.bat` runs it (fresh environment, `pytest tests` and
  `pytest evals\heldout` with DRY_RUN=1 and TRIUMVIRATE_SANDBOX=1), with the home folder beside the code folder.
- One packaging adaptation by the Orchestrator: the three launchers ship in the home folder (a copy is in
  `home_template\`), so `tests/unit/test_misc.py` now looks for them there when they are not in the project root
  (three lines; no assertion changed). Locked tests untouched.
- Result in the release layout: 605 visible + 520 hidden cases passed; `doctor` and `status` against the separate
  home folder worked and created config.toml, data\, logs\ and proposals\ inside the home folder only.

## v1.0.1 (2026-11-11): Windows test fix

**What the owner's PC showed.** `setup_and_test.bat` on Windows 11 / Python 3.15.0 (venv) with v1.0.0:
603 passed, 1 skipped (a POSIX-only case), 1 failed; held-out 520 of 520 passed. The failure was
`tests/unit/test_cli_runner.py::test_run_writes_health_and_refuses_a_second_copy`
(`health["pid"] == first.pid`: 67988 != 10960).

**Cause.** A Windows venv's `.venv\Scripts\python.exe` is CPython's redirector: it runs the base interpreter
as a child process, so `Popen.pid` is the launcher's pid while Meowth writes its own `os.getpid()`.
Behind it was a second Windows-only problem in the same test: `Popen.terminate()` is `TerminateProcess`, so
Meowth's clean-up never ran and the later `open` check could never pass on Windows. Production code was right;
the unit test's assumptions were wrong for Windows.

**Fix (Builder seat).** Only `tests/unit/test_cli_runner.py` (Builder-owned, not locked) and `__version__`.
The test now proves the health pid equals `data/meowth.pid` and `data/dashboard.json`, and equals `first.pid`
except under a Windows venv launcher, where it must be the launcher's direct child (stdlib ctypes snapshot).
On Windows the test stops Meowth with the `SHUTDOWN` file (the request `restart_meowth.bat` makes), with a
bounded fallback that only ever kills the launcher's own child.

**Checks (Orchestrator, Linux, Python 3.13, network blocked).** tests + evals/heldout: 1125 passed, 2 trials,
0 network attempts. Locked tests: all 20 files match `docs/TEST_LOCK.json`. Backtest unchanged
(cagr 0.1155, max_drawdown -0.1700, sharpe 0.840; `backtest_report.json` byte-identical).

**Still to prove on the PC.** `setup_and_test.bat` in `C:\AI Agent\Meowth_v1.0.1`.

## 1.1.0 verification (chat-20261112-meowth-1.1.0)

**Checks (Orchestrator, Linux, Python 3.13, network blocked).** tests + evals/heldout: 1867 passed, 0 failed,
2 trials (66.6 s, 67.6 s), 0 network attempts. Visible (acceptance 1.0 + 1.1, unit): 1050; hidden: 817.
Locked tests: all 34 files match `docs/TEST_LOCK.json`. `meowth/roundtable.py` sha256
aa0bd1901ef8eebefba16c0db9cd632d64ad7516f218c72249c48f81880aa5a3 (roundtable revision 2).
Backtest unchanged (cagr 0.1155, max_drawdown -0.1700, sharpe 0.840; `backtest_report.json` byte-identical).
Before the review fixes the hidden suite failed 1 of 817 (a non-UTF-8 spending file crashed the meter);
the same defect was found by the reviewer (F2) and fixed.

**Still to prove on the PC.** `setup_and_test.bat` in `C:\AI Agent\Meowth_v1.1.0`.

## 1.9.6 (2026-12-01)
tests: 1504 passed, 1 failed (test_every_command_needs_a_home: the known false failure when tests run inside the real home, also on 1.9.5); evals: 820 passed. Windows, the 1.9.5 .venv Python, DRY_RUN=1, TRIUMVIRATE_SANDBOX=1, --import-mode=importlib.
