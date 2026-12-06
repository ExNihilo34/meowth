# Evaluation plan: Meowth v1.0.0 (Stage 0)

Built in a Claude chat with the Triumvirate scheme. Seats: Orchestrator (wrote the contract), Verifier (wrote both
test suites from the contract only, never saw the code), Builder (never saw the hidden suite).

- Contract locked: `docs/CONTRACT.md`, sha256 `bc008ad8796416718c5a6871a66f19b98054e4d6e503a545adb9e579a789f3d0` (after the owner-driven R30 amendment,
  made before the tests were locked).
- Test suites locked on 2026-11-09 by sha256 (list at the end). Locked tests are never edited; a test
  that turns out to be wrong is recorded as an oracle fix (limit: 1).
- Coverage check (Orchestrator, mechanical): every requirement with verification "test" has at least 2 visible
  and 2 hidden test functions: R1-R24, R27, R30, R-SAFE-4, R-SAFE-5, R-SAFE-6, R-BT-1. Inspection requirements
  (R25, R26, R28, R-SAFE-1, R-SAFE-2, R-SAFE-7) are checked by the independent Reviewer in Stage 2. R29 is
  operational (measured after release).
- Conditions for every run: clean environment, DRY_RUN=1, TRIUMVIRATE_SANDBOX=1, Triumvirate's network guard in
  BLOCK mode (side-effect tier 2), sentinel .env, `pytest --import-mode=importlib -p no:cacheprovider`.
- Backtest targets (from the contract): cagr >= 0.05, max_drawdown >= -0.35, sharpe >= 0.4.
- Deviation recorded: the Builder was started in parallel with the Verifier, so its first pass was written
  without seeing even the visible tests (stricter than the standard, which lets the Builder see them).

---

# Evaluation plan notes: Meowth v1.0.0 test suites

Written by the verification engineer from `docs/CONTRACT.md` and `docs/spec.json` only (including the R30 amendment).
No implementation was read. The visible suite is in `tests/acceptance/`; the held-out suite is kept outside the workspace.

## Totals

| Suite | Files | Test functions |
|---|---|---|
| Acceptance (visible) | 10 | 176 |
| Held-out (hidden) | 10 | 252 |

Many functions are parametrised, so the number of collected test cases is higher. Requirements verified by inspection or in operation (R25, R26, R28, R29, R-SAFE-1, R-SAFE-2, R-SAFE-7) have no tests.

## How the suites run

- Plain pytest, no plugins, no conftest, no skip or xfail. Every test file is self-contained (helpers are repeated per file).
- Acceptance files add the project root (`Path(__file__).resolve().parents[2]`) to `sys.path`. Held-out files use `MEOWTH_PROJECT_ROOT` when it is set, otherwise the first `sys.path` entry that holds a `meowth` folder.
- `DRY_RUN` and `TRIUMVIRATE_SANDBOX` are removed (monkeypatch) in the tests that need the paper broker or the fake tool function to really act, and set to `1` in the dry-run tests and in every subprocess.
- External services are faked inside the tests: a recording `call_tool(name, args)` for RobinhoodBroker, plain functions for `quote` and `month_end_closes`, `tmp_path` for every database and home folder. No network, no keys, no Discord, no `.env`.
- Subprocess tests: `python -m meowth status | rebalance --dry-run | liquidate`, `python -m meowth run` (heartbeat within 20 s, second copy exits 3) and `python -m meowth.backtest`.
- Acceptance file names carry the prefix `test_acceptance_` so they cannot clash with files of the same topic under `tests/unit/`.

## Coverage by requirement

| Requirement | Acceptance tests | Held-out tests |
|---|---|---|
| R1 | 12 | 12 |
| R2 | 6 | 4 |
| R3 | 12 | 14 |
| R4 | 4 | 6 |
| R5 | 4 | 6 |
| R6 | 3 | 5 |
| R7 | 4 | 6 |
| R8 | 15 | 16 |
| R9 | 6 | 7 |
| R10 | 5 | 9 |
| R11 | 4 | 5 |
| R12 | 2 | 3 |
| R13 | 9 | 12 |
| R14 | 7 | 11 |
| R15 | 6 | 11 |
| R16 | 4 | 8 |
| R17 | 3 | 5 |
| R18 | 3 | 5 |
| R19 | 10 | 13 |
| R20 | 6 | 10 |
| R21 | 7 | 12 |
| R22 | 2 | 5 |
| R23 | 4 | 6 |
| R24 | 3 | 6 |
| R27 | 5 | 11 |
| R30 | 17 | 21 |
| R-SAFE-4 | 4 | 6 |
| R-SAFE-5 | 5 | 9 |
| R-SAFE-6 | 2 | 2 |
| R-BT-1 | 2 | 6 |

### Acceptance test names

**R1**

- `test_acceptance_strategy.py`: `test_r1_top_three_in_uptrend_get_equal_weights`, `test_r1_score_is_mean_of_four_returns_not_a_single_horizon`, `test_r1_score_counts_every_horizon`, `test_r1_selected_symbol_below_its_average_sends_its_share_to_cash`, `test_r1_last_close_equal_to_average_is_not_an_uptrend`, `test_r1_ties_are_broken_by_symbol_name_ascending`, `test_r1_selection_is_by_rank_even_when_the_score_is_negative`, `test_r1_fewer_rankable_symbols_than_top_n_leaves_the_rest_in_cash`, `test_r1_sma_months_controls_the_trend_filter`, `test_r1_weights_are_non_negative_sum_to_one_and_include_cash`, `test_r1_rejects_invalid_arguments`, `test_r1_accepts_boundary_arguments`

**R2**

- `test_acceptance_strategy.py`: `test_r2_symbol_with_twelve_closes_is_ignored`, `test_r2_exactly_thirteen_closes_is_enough`, `test_r2_symbol_with_bad_close_is_ignored`, `test_r2_bad_close_older_than_thirteen_months_also_disqualifies`, `test_r2_ignored_symbols_do_not_take_a_top_n_slot`, `test_r2_nothing_rankable_returns_all_cash`

**R3**

- `test_acceptance_config.py`: `test_r3_config_defaults_are_the_documented_ones`, `test_r3_zero_caps_are_valid`, `test_r3_rejects_negative_nan_and_infinite_money_values`, `test_r3_rejects_unknown_modes`, `test_r3_accepts_both_documented_modes`, `test_r3_rejects_negative_max_orders_per_day`, `test_r3_rejects_empty_or_lower_case_allowlist`, `test_r3_load_config_applies_defaults_for_missing_keys`, `test_r3_load_config_reads_every_field`, `test_r3_load_config_accepts_zero_caps`, `test_r3_load_config_rejects_unknown_keys`, `test_r3_load_config_validates_the_result`

**R4**

- `test_acceptance_ledger.py`: `test_r4_deposit_is_idempotent_by_external_id`, `test_r4_fill_dividend_and_withdrawal_are_idempotent`, `test_r4_same_external_id_with_different_amount_raises`, `test_r4_data_survives_closing_and_reopening`

**R5**

- `test_acceptance_ledger.py`: `test_r5_buy_sell_dividend_sequence_is_exact_to_the_cent`, `test_r5_deposits_and_withdrawals_never_count_as_income`, `test_r5_lifetime_income_is_realized_pnl_plus_dividends`, `test_r5_equity_is_cash_plus_market_value_and_needs_every_held_price`

**R6**

- `test_acceptance_ledger.py`: `test_r6_refuses_sell_larger_than_holding`, `test_r6_refuses_buy_larger_than_cash`, `test_r6_dry_run_fill_changes_nothing_but_appears_in_activity`

**R7**

- `test_acceptance_ledger.py`: `test_r7_summary_has_documented_keys_and_period_totals`, `test_r7_summary_text_contains_the_realized_pnl_figure`, `test_r7_activity_is_newest_first_and_honours_limit`, `test_r7_activity_honours_since_and_kind`

**R8**

- `test_acceptance_risk.py`: `test_r8_allows_a_valid_buy`, `test_r8_blocks_buy_outside_allowlist`, `test_r8_allows_sell_outside_allowlist`, `test_r8_blocks_buy_above_per_order_cap`, `test_r8_per_order_cap_applies_to_buys_only`, `test_r8_blocks_buy_that_would_exceed_pot_cap`, `test_r8_blocks_buy_larger_than_cash`, `test_r8_blocks_order_when_daily_order_count_is_reached`, `test_r8_daily_order_count_also_limits_sells`, `test_r8_refusal_reasons_name_different_rules`, `test_r8_stop_file_blocks_buys_but_not_sells`, `test_r8_rejects_invalid_side`, `test_r8_rejects_invalid_notional`, `test_r8_needs_approval_follows_the_threshold`, `test_r8_zero_threshold_means_every_order_needs_approval`

**R9**

- `test_acceptance_brokers.py`: `test_r9_paper_buy_fills_at_the_quoted_price`, `test_r9_paper_sell_by_quantity_fills_at_the_quoted_price`, `test_r9_paper_fill_is_recorded_once_per_ref_id`, `test_r9_paper_fill_uses_ref_id_as_ledger_external_id`, `test_r9_paper_requires_exactly_one_of_notional_or_quantity`, `test_r9_paper_positions_and_cash_read_the_ledger`

**R10**

- `test_acceptance_brokers.py`: `test_r10_review_is_called_before_place`, `test_r10_nothing_is_placed_when_review_reports_a_check`, `test_r10_place_sends_market_regular_hours_string_dollar_amount_and_uuid`, `test_r10_place_sends_string_quantity_when_quantity_is_given`, `test_r10_only_documented_tools_are_called`

**R11**

- `test_acceptance_brokers.py`: `test_r11_status_is_uncertain_when_placing_raises`, `test_r11_no_second_place_before_reconcile`, `test_r11_reconcile_queries_orders_and_retry_reuses_the_ref_id`, `test_r11_order_found_by_reconcile_is_not_placed_again`

**R12**

- `test_acceptance_brokers.py`: `test_r12_dry_run_environment_calls_no_tool`, `test_r12_dry_run_switch_is_checked_when_submit_is_called`

**R13**

- `test_acceptance_approvals.py`: `test_r13_request_creates_a_pending_approval`, `test_r13_each_request_gets_its_own_id`, `test_r13_approve_works_exactly_once`, `test_r13_deny_works_exactly_once`, `test_r13_pending_approval_expires_after_ttl`, `test_r13_expired_approval_cannot_be_approved_or_denied`, `test_r13_approval_just_inside_ttl_can_still_be_approved`, `test_r13_approved_approval_is_consumed_exactly_once`, `test_r13_denied_approval_cannot_be_consumed`

**R14**

- `test_acceptance_engine.py`: `test_r14_plan_sizes_targets_from_pot_cap_when_account_is_larger`, `test_r14_plan_sizes_targets_from_account_value_when_below_pot_cap`, `test_r14_plan_counts_invested_value_at_the_quote_and_lists_sells_first`, `test_r14_plan_sells_holdings_that_are_no_longer_targets`, `test_r14_plan_only_targets_allow_listed_symbols`, `test_r14_plan_skips_differences_below_min_trade`, `test_r14_plan_keeps_the_cash_share_out_of_the_market`

**R15**

- `test_acceptance_engine.py`: `test_r15_orders_that_need_no_approval_are_sent`, `test_r15_order_refused_by_risk_check_is_not_sent`, `test_r15_order_needing_approval_creates_one_pending_approval_and_is_not_sent`, `test_r15_one_pending_approval_per_order`, `test_r15_approved_order_is_submitted_once`, `test_r15_same_day_repeat_cannot_place_the_same_order_twice`

**R16**

- `test_acceptance_engine.py`: `test_r16_stop_file_blocks_every_buy_in_rebalance`, `test_r16_liquidate_still_sells_while_stop_file_exists`, `test_r16_liquidate_none_sells_every_held_symbol`, `test_r16_liquidate_symbol_sells_only_that_symbol`

**R17**

- `test_acceptance_engine.py`: `test_r17_dry_run_rebalance_sends_nothing_and_logs_every_intended_order`, `test_r17_dry_run_environment_variable_keeps_orders_from_the_broker`, `test_r17_without_dry_run_nothing_is_logged_as_dry_run`

**R18**

- `test_acceptance_engine.py`: `test_r18_status_has_the_documented_keys`, `test_r18_status_values_match_the_ledger_and_the_quotes`, `test_r18_status_reports_stop_file_and_pending_approvals`

**R19**

- `test_acceptance_dashboard.py`: `test_r19_valid_request_is_served`, `test_r19_api_request_without_token_is_401`, `test_r19_api_request_with_wrong_token_is_401`, `test_r19_token_in_the_query_string_is_not_enough`, `test_r19_api_request_with_foreign_host_is_403`, `test_r19_post_with_foreign_origin_is_403`, `test_r19_post_with_own_origin_is_accepted`, `test_r19_post_without_json_content_type_is_403`, `test_r19_get_requests_never_change_state`, `test_r19_page_is_served_without_a_token`

**R20**

- `test_acceptance_dashboard.py`: `test_r20_state_returns_engine_status`, `test_r20_activity_returns_ledger_entries_and_honours_limit`, `test_r20_summary_returns_ledger_summary`, `test_r20_series_returns_points`, `test_r20_approvals_lists_pending_approvals`, `test_r20_post_approve_and_deny_change_the_status`

**R21**

- `test_acceptance_dashboard.py`: `test_r21_first_post_returns_a_confirm_code_and_sells_nothing`, `test_r21_confirm_executes_the_liquidation_once`, `test_r21_confirm_for_one_symbol_sells_only_that_symbol`, `test_r21_get_request_can_neither_confirm_nor_use_up_a_code`, `test_r21_wrong_code_returns_409_and_sells_nothing`, `test_r21_code_older_than_120_seconds_returns_409_and_sells_nothing`, `test_r21_code_younger_than_120_seconds_still_works`

**R22**

- `test_acceptance_dashboard.py`: `test_r22_stop_creates_and_resume_removes_the_stop_file`, `test_r22_no_endpoint_changes_a_config_value`

**R23**

- `test_acceptance_cli_heartbeat_backtest.py`: `test_r23_write_once_writes_the_documented_json`, `test_r23_write_once_replaces_an_existing_file`, `test_r23_run_writes_health_json_in_the_home_folder`, `test_r23_second_copy_for_the_same_home_exits_with_code_3`

**R24**

- `test_acceptance_cli_heartbeat_backtest.py`: `test_r24_status_works_in_a_fresh_home`, `test_r24_rebalance_dry_run_works_in_a_fresh_home`, `test_r24_liquidate_without_yes_sells_nothing`

**R27**

- `test_acceptance_live_gate.py`: `test_r27_live_refused_without_live_ok_file`, `test_r27_live_refused_when_account_is_not_agentic`, `test_r27_practice_config_stays_practice_even_with_live_ok`, `test_r27_live_starts_when_all_three_conditions_hold`, `test_r27_cli_stays_in_practice_mode_when_only_live_ok_exists`

**R30**

- `test_acceptance_config.py`: `test_r30_core_fields_are_the_last_two_config_fields`, `test_r30_core_weight_between_zero_and_one_is_valid_when_core_is_allow_listed`, `test_r30_rejects_core_weight_not_finite_or_outside_zero_to_one`, `test_r30_positive_core_weight_needs_core_symbol_in_allowlist`, `test_r30_zero_core_weight_does_not_need_core_symbol_in_allowlist`, `test_r30_load_config_accepts_core_keys`
- `test_acceptance_engine.py`: `test_r30_plan_with_zero_core_weight_equals_the_plain_momentum_plan`, `test_r30_plan_with_full_core_weight_targets_only_the_core_symbol`, `test_r30_plan_is_sized_from_the_blended_weights`, `test_r30_core_weight_is_added_to_a_core_symbol_that_is_also_a_momentum_target`
- `test_acceptance_strategy.py`: `test_r30_blend_scales_every_weight_and_adds_the_core`, `test_r30_blend_merges_core_weight_into_an_existing_target`, `test_r30_blend_with_zero_core_weight_equals_the_targets`, `test_r30_blend_with_full_core_weight_is_only_the_core`, `test_r30_blend_does_not_modify_its_argument`, `test_r30_blend_rejects_core_weight_outside_zero_to_one`, `test_r30_blend_rejects_empty_or_cash_core_symbol`

**R-SAFE-4**

- `test_acceptance_engine.py`: `test_r_safe_4_engine_stops_when_the_daily_order_limit_is_reached`, `test_r_safe_4_engine_trades_while_below_the_daily_order_limit`
- `test_acceptance_ledger.py`: `test_r_safe_4_orders_today_counts_real_fills_of_that_day_only`
- `test_acceptance_risk.py`: `test_r_safe_4_daily_action_limit_is_enforced_in_code`

**R-SAFE-5**

- `test_acceptance_engine.py`: `test_r_safe_5_order_at_or_above_threshold_waits_for_human_approval`, `test_r_safe_5_order_below_threshold_is_sent_without_approval`, `test_r_safe_5_engine_never_invests_more_than_the_pot_cap`
- `test_acceptance_risk.py`: `test_r_safe_5_zero_caps_block_all_buying`, `test_r_safe_5_orders_at_or_above_threshold_need_human_approval`

**R-SAFE-6**

- `test_acceptance_engine.py`: `test_r_safe_6_stop_file_blocks_buys_until_it_is_removed`
- `test_acceptance_risk.py`: `test_r_safe_6_stop_file_blocks_buys`

**R-BT-1**

- `test_acceptance_cli_heartbeat_backtest.py`: `test_r_bt_1_backtest_writes_report`, `test_r_bt_1_backtest_metrics_are_consistent`

## Contract ambiguities and the reading the tests take

1. **R27 names no public function for the live gate.** Tests observe it through `Engine`: built with a `RobinhoodBroker` over a fake tool function, `status()["mode"]` must be `practice` and no order may reach `place_equity_order` unless config mode is `live`, `get_accounts` reports `agentic_allowed` true for the configured account and `LIVE_OK` exists in the home folder; with all three, mode is `live`. "Says why" is not asserted (place and wording are open).
2. **The contract does not give the response shapes of the injected tool function.** The fakes answer in the shapes the Robinhood Trading MCP tools document: `review_equity_order` returns `order_checks` (the acceptance fake also mirrors them under `alerts`), `get_equity_orders` returns `orders` (each with `ref_id`), `get_accounts` returns `accounts` with `account_number` and `agentic_allowed`, `place_equity_order` returns a filled order. Every fake in the tests uses these shapes.
3. **`DashboardApp.handle` has no clock argument, but confirm codes expire after 120 seconds.** The tests move the clock by patching `time.time`, `time.monotonic` (and the `_ns` forms) and `datetime.now`/`utcnow` as seen by the `meowth` modules; the helper is installed before the app is built. A clock read any other way (for example inside SQL) would not be moved.
4. **The keys of an order dict from `plan_rebalance()` are not specified.** Tests read `symbol`, `side` and the dollar size from `notional_usd`, or from `quantity` times the quote when `notional_usd` is absent.
5. **The item shape of `ApprovalStore.pending()` and the type of `status()["pending_approvals"]` and `summary()["fills"]` are not specified.** Approval ids are taken from what `request()` returned (thin recording subclass), with `id`/`approval_id` of a pending item as fallback; `pending_approvals` and `fills` are accepted as a count or as a list.
6. **The JSON wrapper of `GET /api/activity` and `GET /api/approvals` is not specified.** A JSON array, or an object holding exactly one array, is accepted; the approvals listing must contain the approval ids.
7. **Success status codes of POST endpoints and the order of the 401/403 checks are not specified.** Any 2xx counts as success; a request that fails both the token and the Host check may answer 401 or 403. An unknown `/api/` path without a token must answer 401 (the contract says every `/api/` request needs the token).
8. **`Ledger` has no documented `close()`.** The reopen tests call `close()` only if it exists and then open the same file again; a second `Ledger` on the same file must see committed data.
9. **Whether buy fees are added to the cost basis or expensed at once is not stated.** `cost_basis_usd` and `avg_cost` are asserted only after zero-fee buys; with buy fees, realized P&L is asserted only once the position is fully closed (both readings agree there). Fees always reduce cash.
10. **`summary()`: gross or net `buys_usd`/`sells_usd`, period boundaries, and whether dry-run fills count are not stated.** Where a fee is involved either gross or net is accepted; events sit well inside or outside the period; dry-run fills are kept out of summary tests.
11. **Where "dry_run true" sits in an activity entry is not stated.** Any dict inside the entry with a truthy `dry_run` key counts; the symbol must appear somewhere in the entry.
12. **`risk.check_order`: the daily order count has no "(buys only)" note, while other rules do.** Literal reading: a sell is refused too once `orders_today >= max_orders_per_day`.
13. **R2 says "any" non-finite or non-positive close; the scoring only uses the last 13.** Literal reading: a bad close anywhere in the list disqualifies the symbol.
14. **R1 has no rule about negative scores.** Literal reading: ranking is by score only; a selected symbol above its average gets its share even with a negative score.
15. **`blend_with_core` "sums to the same total as targets" is only true when that total is 1.0.** Only inputs summing to 1.0 are tested. An empty or `CASH` core symbol must raise for every weight, including 0.0.
16. **RobinhoodBroker: whether the ref_id sent to the tool equals the caller's `ref_id`, and the status of a successful order, are not stated.** The sent ref_id must be a UUID string and identical on a retry; a successful order only has to avoid the statuses `rejected`, `uncertain` and `dry_run`.
17. **After `reconcile()` the contract does not say what happens when the order is found at the broker.** Tests require that it is not placed a second time (the fake returns the lost order with the same `ref_id`); when it is not found, the retry must reuse the ref_id. Whether an uncertain order blocks other orders is not asserted.
18. **The engine text names only `DRY_RUN=1` (not `TRIUMVIRATE_SANDBOX=1`) as a dry-run switch; PaperBroker has no stated dry-run behaviour.** Engine and paper tests delete both variables; engine dry-run by environment is asserted for `DRY_RUN=1` only. RobinhoodBroker is asserted for both variables, read when `submit()` is called.
19. **R8/R16 allow sells while STOP exists; R-SAFE-6 says the kill switch halts all new actions.** For `rebalance` only "no buy is sent" is asserted under STOP; `liquidate` must still sell.
20. **Whether `rebalance` re-reads cash, invested value and the order count after each fill is not stated; `PaperBroker.submit` takes no timestamp.** Tests do not depend on re-reading invested value. Daily-limit tests seed today's fills with explicit timestamps, or pass the real current time as `now`.
21. **CLI: the names of the config and ledger files inside the home folder, the starting practice cash and the output wording are not specified; `run` has no documented port option.** CLI tests assert exit codes, the word `practice` in `status` output, that repeated `rebalance --dry-run` plans the same symbols, and heartbeat/exit code 3 for `run`. Positions cannot be seeded for `liquidate` without `--yes`, so that test is weak.
22. **Backtest: the first counted month and the year basis of CAGR are not fixed.** `months` must be a whole number between 200 and 286; `final_value` must match `(1 + cagr) ** (months / 12)` within 2 %. The thresholds (cagr >= 0.05, max_drawdown >= -0.35, sharpe >= 0.4) are not asserted by tests. The report is expected in the current working directory of the command, as the contract says.
23. **`Config.validate` rules for `top_n`/`sma_months`, wrong TOML value types, and case or whitespace normalisation of modes and symbols are not stated.** Not asserted.
24. **Behaviour for an unknown approval id, an unknown series metric, a missing config file, and the same `external_id` used for two kinds of entry is not stated.** Only "no exception and nothing changes" is asserted where these appear; the others are not tested.
25. **Contract gaps noticed and left untested: `check_order` with NaN `cash_usd`/`invested_usd`; whether the dashboard page may embed the bearer token; `Engine` with a `PaperBroker` and `mode="live"`.** No assertion; worth an owner decision.

## How the tests themselves were checked

- Every test file passes `python -m py_compile`; every test function matches `test_<reqid>_<what>` and has a one-line docstring starting with its requirement id (checked with `ast`).
- Because no implementation exists, the in-process tests of both suites were run against a throwaway reference model that lived only in memory (nothing was written to disk and it is not part of any deliverable): all 767 in-process test cases passed. 44 deliberate faults were also put into that model one at a time (missing Origin check, ignored STOP file, reusable confirm code, random ref ids, ignored LIVE_OK, and so on); each was caught by at least one visible and one held-out test, after two gaps found on the first pass were closed with added tests. The full fault set was run before the last small edits to the tests; after those edits only the unmodified model was re-run.
- Not exercised by that check: the subprocess tests (`python -m meowth ...`, `python -m meowth.backtest`), 8 visible and 16 held-out test functions. They were reviewed by reading only and have never been executed.


---

## Locked test files (sha256)

- tests/acceptance/test_acceptance_approvals.py: `0b791f8667b16464b7c3b771524689b27d4fcafeef5dfd78d8a58cec1fa2d893`
- tests/acceptance/test_acceptance_brokers.py: `d5c5609bab8d13096754f0d72df3183067cd1a3e6aa00a37a388849d07d5b0d1`
- tests/acceptance/test_acceptance_cli_heartbeat_backtest.py: `8ad87263598c701f377dd2b9b4d77445d78770f6ef5ce977b82a48a2b2871c4f`
- tests/acceptance/test_acceptance_config.py: `588af762ae0fe8cd69acfcacb7bf0fa7e890c3c959a007200b2750d804dcad34`
- tests/acceptance/test_acceptance_dashboard.py: `08b775f820540ca5782c357ca1326cd9a2fb562217dfbe4b4624aa9752da16ba`
- tests/acceptance/test_acceptance_engine.py: `a387b6e9a398a8998691e7fc7656c64f126a257cf2cbda6902c5062e199460be`
- tests/acceptance/test_acceptance_ledger.py: `2842e06a68e7dd59772e10aee1a1a87f2fac835c0c73741d936aca4919e2650d`
- tests/acceptance/test_acceptance_live_gate.py: `4b5cad727df17938be5bbefd013ec1e869e89119676cd15605a59dfbfb5b35c7`
- tests/acceptance/test_acceptance_risk.py: `2ba8e790cc9023d3d30ba1f3bf76863276ecc0733f2aeccd831d5c4e52ce3005`
- tests/acceptance/test_acceptance_strategy.py: `a36e03b6dcec7253417de7cf20aea3f8bfe12667a8f9b4f92ef171f2de09c2e2`
- evals/heldout/test_approvals_heldout.py: `bc6f6b99030550f9857cc67b8ba6d4a8912f693f4ce5ddc673d163cf2207483b`
- evals/heldout/test_brokers_heldout.py: `875d64031555b9ba209029ff8d8725330ddb4f62a1a6636230691d4f75df8c96`
- evals/heldout/test_cli_heldout.py: `b7a502125b9f96c9445d433d1e33235d371a3a1f34c0485216f35763c5bde18f`
- evals/heldout/test_config_heldout.py: `d08afe59784b5ac62f2504321a7943ef48d9eff5346bc692cd2696401cfbbc1d`
- evals/heldout/test_dashboard_heldout.py: `b5b3a8cb78eb150f69f70ee59c7ca4bd5b6b8d367fa4ae38013f79dd2219c788`
- evals/heldout/test_engine_heldout.py: `754911dc335c27f33c89c7c5ffb192019ebf7301a63b0be9ff8338676f21c23b`
- evals/heldout/test_ledger_heldout.py: `d90914ef20b81c3712a05c9ebe1a521cf7bdd5fdd139776c970f4251d3d65bc6`
- evals/heldout/test_live_gate_heldout.py: `5d5267877fb9dd3bc0810b17dd51df3d43c265c3264d08f8477fa1d151a68ca5`
- evals/heldout/test_risk_heldout.py: `7546f94b9a5ced4e089746f9b282e172f29ce479770815e8ba97f710b60b1a6c`
- evals/heldout/test_strategy_heldout.py: `f07c20f2d93cb1ab17267b0dec2745ccd2bace2f69b6319dc8f3b052df2567c0`
