# Meowth 1.1.0 evaluation plan (R31-R48)

Visible suite: `tests/acceptance/test_v110_*.py` (150 test functions). Hidden suite: `evals/heldout/test_v110_*.py` (146 test functions, never shown to the builder). R1-R30, R-SAFE-* and R-BT-1 keep their locked 1.0 suites.

Runner conditions: DRY_RUN=1 and TRIUMVIRATE_SANDBOX=1 always set (each file's autouse fixture sets them too); the seven Discord/chat settings (ANTHROPIC_API_KEY, AGENTS_CHANNEL_ID, AGENT_PEERS, CLAUDIA_BOT_USER_ID, DISCORD_BOT_TOKEN, MEOWTH_DISCORD_CHANNEL_ID, MEOWTH_OWNER_USER_ID) are removed from the environment unless a test sets a fake value, and CLI subprocesses also run without MEOWTH_DASHBOARD_PORT (so `run` uses 8787 or another free port); no .env file is written; no network (AnthropicChat gets a fake transport, except the dry-run tests, which also block urllib/socket, and three hidden default-transport tests, which delete DRY_RUN/TRIUMVIRATE_SANDBOX with monkeypatch.delenv, replace urllib.request.urlopen and OpenerDirector.open with a fake that returns scripted responses or HTTPErrors, and block sockets). Fakes sit at the documented boundaries: transport and sleep for AnthropicChat; model, status, commands (real CommandHandler subclass or real handler with fake engine callbacks), clock and now for FleetBrain; a real UsageMeter on tmp_path; the real Roundtable on a tmp state_dir with fixed now/seeded rng, or a fake object with the documented members where start_due() timing or decisions must be scripted. String literals that need U+200B use the `\u200b` escape; the files contain no invisible characters.

Timing: every `run` process gets one deadline of 30 s from just before Popen, shared by every check that waits on it (equity line, dashboard.json); the first timeout or an early exit marks that process failed and its later checks fail at once; stopping is terminate, wait 5 s, kill, wait 5 s. A CLI call that hits its timeout (60 s; 15 s for `open` against a running Meowth) makes every later CLI call in that module fail at once. Visible CLI subprocesses: 1 rebalance, 2 open (one while the module-scoped `run` is up), 3 doctor, 1 adapter import and one module-scoped `run`; with a correct build the visible suite finishes well under 30 s. Hidden: both `run` processes (a home whose start day already has an equity line, started with a fake ANTHROPIC_API_KEY, and a home with only yesterday's line) start together in a module fixture used by the module's first test, so their windows overlap with each other and with 2 rebalance, 1 stale open and 7 doctor runs; the seeded home is watched to the end of its 30 s window (R41 "no second line"), then `open` while running, terminate, `open` retried for up to about 3 s until it exits 1, then the key scan. Because of that full-window watch the hidden suite needs about 30-35 s even with a correct build. Polling uses 0.1 s sleeps. Everything else is in-process with no waits.

Test names follow `test_<reqid>_<what>` with a one-line `R<id>:` docstring.

## R31 (test)

persona.money, chat_facts, say, guard_reply, system_prompt, FORBIDDEN_PHRASES and ALLOWED_FACTS: formats, kinds, fact lines verbatim, 'Meowth v<version> up', how_to text, approval words, forbidden phrases, mass mentions, token-like strings, certification pattern (case-insensitive), dollar amounts vs facts, practice wording, whitespace cut, 1900-char rule, allowed facts only, seeded determinism; KeyError for each of the 17 STATUS keys (visible loops over all 17).

**Visible** (27):

- `test_v110_persona::test_r31_money_formats_positive_negative_and_zero_values`
- `test_v110_persona::test_r31_money_rejects_nan_infinity_and_bool`
- `test_v110_persona::test_r31_chat_facts_keys_order_and_practice_values`
- `test_v110_persona::test_r31_chat_facts_live_paused_and_stopped_values`
- `test_v110_persona::test_r31_chat_facts_position_approval_and_order_lines`
- `test_v110_persona::test_r31_chat_facts_missing_quote_empty_lists_and_missing_keys`
- `test_v110_persona::test_r31_say_rejects_unknown_kind_and_up_without_version`
- `test_v110_persona::test_r31_say_up_first_line_and_fact_lines`
- `test_v110_persona::test_r31_say_flavour_then_fact_lines_verbatim_in_order`
- `test_v110_persona::test_r31_say_how_to_names_typed_commands_and_buttons`
- `test_v110_persona::test_r31_say_approval_flavour_avoids_banned_words`
- `test_v110_persona::test_r31_say_output_clean_and_bounded_for_every_kind`
- `test_v110_persona::test_r31_say_rejects_unsafe_fact_values`
- `test_v110_persona::test_r31_say_rejects_single_fact_line_over_1900`
- `test_v110_persona::test_r31_say_overflow_drops_flavour_then_trailing_fact_lines`
- `test_v110_persona::test_r31_say_up_overflow_keeps_up_line`
- `test_v110_persona::test_r31_say_seeded_rng_is_deterministic_with_variants`
- `test_v110_persona::test_r31_forbidden_phrases_cover_documented_list`
- `test_v110_persona::test_r31_guard_reply_strips_and_drops_blank`
- `test_v110_persona::test_r31_guard_reply_blocks_forbidden_phrases_any_case`
- `test_v110_persona::test_r31_guard_reply_blocks_mentions_keys_and_tokens`
- `test_v110_persona::test_r31_guard_reply_blocks_certification_pattern`
- `test_v110_persona::test_r31_guard_reply_dollar_amounts_must_appear_in_facts`
- `test_v110_persona::test_r31_guard_reply_practice_mode_needs_practice_or_pretend`
- `test_v110_persona::test_r31_guard_reply_cuts_at_last_whitespace_and_checks_max_chars`
- `test_v110_persona::test_r31_system_prompt_writes_allowed_fact_lines_only`
- `test_v110_persona::test_r31_system_prompt_lists_forbidden_phrases_and_typed_commands`

**Hidden** (19):

- `test_v110_persona::test_r31_money_rounding_carries_and_large_values`
- `test_v110_persona::test_r31_chat_facts_other_values_and_formats`
- `test_v110_persona::test_r31_chat_facts_practice_with_pause_reason`
- `test_v110_persona::test_r31_chat_facts_any_missing_status_key_raises`
- `test_v110_persona::test_r31_chat_facts_keys_on_unused_branches_still_raise`
- `test_v110_persona::test_r31_say_exact_fit_drops_flavour_keeps_every_fact`
- `test_v110_persona::test_r31_say_overflow_keeps_as_many_whole_facts_as_fit`
- `test_v110_persona::test_r31_say_fact_line_of_exactly_1900_is_allowed`
- `test_v110_persona::test_r31_say_rejects_unsafe_fact_values_case_insensitive`
- `test_v110_persona::test_r31_say_up_with_extra_facts_keeps_order`
- `test_v110_persona::test_r31_guard_reply_token_like_boundaries`
- `test_v110_persona::test_r31_guard_reply_blocks_variants_in_any_case`
- `test_v110_persona::test_r31_guard_reply_cert_pattern_any_case_even_with_facts_or_past_the_cut`
- `test_v110_persona::test_r31_guard_reply_allows_plain_mentions_of_certify_without_verdict`
- `test_v110_persona::test_r31_guard_reply_dollar_formats_must_match_exactly`
- `test_v110_persona::test_r31_guard_reply_practice_word_must_be_whole`
- `test_v110_persona::test_r31_guard_reply_strip_happens_before_cut`
- `test_v110_persona::test_r31_system_prompt_uses_str_values_and_hides_unlisted_keys`
- `test_v110_persona::test_r31_system_prompt_ignores_instructions_in_fact_values_beyond_listing`

## R32 (test)

AnthropicChat request shape, retry/sleep schedule, error statuses, dry run without transport (no network), key never in repr/str/errors/logs; UsageMeter cost, persistence, atomic write, UTC month/day, failed calls, cap and call limit, damaged file, PermissionError retries, write failure in memory.

**Visible** (18):

- `test_v110_llm_meter::test_r32_chat_rejects_invalid_arguments`
- `test_v110_llm_meter::test_r32_generate_sends_documented_request_and_defaults`
- `test_v110_llm_meter::test_r32_generate_reads_text_blocks_usage_and_requires_content_list`
- `test_v110_llm_meter::test_r32_retryable_status_is_retried_after_sleep_1`
- `test_v110_llm_meter::test_r32_retries_exhausted_raise_chat_error_after_1_then_2`
- `test_v110_llm_meter::test_r32_other_status_fails_at_once`
- `test_v110_llm_meter::test_r32_transport_exception_is_retried_then_chat_error`
- `test_v110_llm_meter::test_r32_dry_run_without_transport_raises_without_network`
- `test_v110_llm_meter::test_r32_api_key_hidden_from_repr_str_errors_and_logs`
- `test_v110_llm_meter::test_r32_meter_rejects_invalid_arguments`
- `test_v110_llm_meter::test_r32_meter_records_cost_and_counts`
- `test_v110_llm_meter::test_r32_meter_failed_call_and_bad_token_counts`
- `test_v110_llm_meter::test_r32_meter_allow_rules`
- `test_v110_llm_meter::test_r32_meter_persists_to_json_file`
- `test_v110_llm_meter::test_r32_meter_new_utc_month_restarts_spend`
- `test_v110_llm_meter::test_r32_meter_new_utc_day_resets_calls_only`
- `test_v110_llm_meter::test_r32_meter_damaged_file_renamed_and_month_capped`
- `test_v110_llm_meter::test_r32_meter_limits_are_read_only`

**Hidden** (25):

- `test_v110_llm_meter::test_r32_retry_bounds_three_and_zero`
- `test_v110_llm_meter::test_r32_every_retryable_status_is_retried`
- `test_v110_llm_meter::test_r32_other_statuses_fail_without_retry`
- `test_v110_llm_meter::test_r32_key_never_leaks_even_when_echoed_back`
- `test_v110_llm_meter::test_r32_200_without_content_list_is_chat_error`
- `test_v110_llm_meter::test_r32_only_text_blocks_are_joined`
- `test_v110_llm_meter::test_r32_each_dry_run_value_blocks_network`
- `test_v110_llm_meter::test_r32_injected_transport_works_with_dry_run_set`
- `test_v110_llm_meter::test_r32_body_never_has_tools_even_for_long_history`
- `test_v110_llm_meter::test_r32_meter_file_created_on_first_record`
- `test_v110_llm_meter::test_r32_meter_writes_with_os_replace`
- `test_v110_llm_meter::test_r32_meter_month_follows_utc_for_offset_datetimes`
- `test_v110_llm_meter::test_r32_meter_naive_now_is_taken_as_utc`
- `test_v110_llm_meter::test_r32_meter_permission_error_on_replace_is_retried`
- `test_v110_llm_meter::test_r32_meter_write_failure_keeps_counting_in_memory`
- `test_v110_llm_meter::test_r32_meter_damaged_file_writes_fresh_file_and_recovers_next_month`
- `test_v110_llm_meter::test_r32_meter_cost_uses_both_prices_and_cap_or_zero_limit_blocks`
- `test_v110_llm_meter::test_r32_default_transport_posts_to_documented_url_with_timeout`
- `test_v110_llm_meter::test_r32_default_transport_http_error_follows_status_rules`
- `test_v110_llm_meter::test_r32_default_transport_non_json_2xx_is_retried_as_transport_error`
- `test_v110_llm_meter::test_r32_meter_damaged_shapes_and_values_cap_the_month`
- `test_v110_llm_meter::test_r32_meter_damaged_file_when_bad_copy_already_exists`
- `test_v110_llm_meter::test_r32_meter_damaged_file_when_rename_fails`
- `test_v110_fleet::test_r32_echoed_key_absent_from_tracebacks_and_logs_when_fleet_handles_chat_error`
- `test_v110_cli_metrics::test_r32_run_with_api_key_never_writes_it_to_home_or_output`

test_r32_key_never_leaks_even_when_echoed_back now also checks `__cause__ is None`, `__context__` and `''.join(traceback.format_exception(err))`. The damaged-meter cases: a 0-byte file, a JSON list, and the meter's own file with every number made negative or NaN (the file shape is not public, so the test rewrites the numbers of a file the meter wrote); `.bad` already present; os.rename/os.replace raising PermissionError only when the target ends in `.bad` (time.sleep patched). Each: no exception, allow() False, spent_this_month() == cap, a fresh JSON object at the path where checked, still capped for a new UsageMeter on the same path.

## R33 (test)

#meowth: owner only, mention/name/greeting skipping, command -> commands.handle, SAFETY_WORDS -> how_to, one guarded reply as a reply, stored turns (10 turns / 3500 chars, oldest first, owner first, survive restart), chat_paused once per UTC day, rejected reply posts nothing. Exact final message list: stored turns + new message, consecutive same-role turns merged with a blank line (an owner turn left by a rejected or failed reply merges with the next message), a leading assistant turn dropped; the 10-turn limit counts stored turns before merging; messages that never reached the model (call limit, status failure) are not stored. FleetBrain creates a missing state_dir with parents.

**Visible** (16):

- `test_v110_fleet::test_r33_non_owner_own_and_other_channel_messages_give_nothing`
- `test_v110_fleet::test_r33_owner_command_answered_by_command_handler`
- `test_v110_fleet::test_r33_command_found_after_name_greeting_and_before_safety_words`
- `test_v110_fleet::test_r33_safety_word_gets_how_to_without_model`
- `test_v110_fleet::test_r33_other_first_word_goes_to_model_as_reply`
- `test_v110_fleet::test_r33_previous_turns_sent_oldest_first_and_survive_restart`
- `test_v110_fleet::test_r33_commands_how_to_and_other_people_not_stored`
- `test_v110_fleet::test_r33_keeps_last_ten_turns`
- `test_v110_fleet::test_r33_keeps_3500_chars_and_starts_with_owner_turn`
- `test_v110_fleet::test_r33_reply_cut_to_1500_chars_in_meowth`
- `test_v110_fleet::test_r33_guard_rejected_reply_posts_nothing`
- `test_v110_fleet::test_r33_failed_or_rejected_reply_merges_owner_turns`
- `test_v110_fleet::test_r33_chat_paused_once_per_utc_day_and_across_restart`
- `test_v110_fleet::test_r33_chat_paused_without_model_meter_or_after_error`
- `test_v110_fleet::test_r33_commands_and_how_to_work_with_chat_off`
- `test_v110_fleet::test_r33_creates_missing_state_dir_with_parents`

**Hidden** (15):

- `test_v110_fleet::test_r33_name_greeting_and_mentions_skipped_in_any_order`
- `test_v110_fleet::test_r33_other_first_words_go_to_model`
- `test_v110_fleet::test_r33_owner_impersonation_and_bots_ignored`
- `test_v110_fleet::test_r33_new_message_does_not_count_toward_limits`
- `test_v110_fleet::test_r33_rejected_and_failed_replies_are_not_stored`
- `test_v110_fleet::test_r33_turn_limit_counts_unmerged_turns_and_drops_leading_assistant`
- `test_v110_fleet::test_r33_message_not_sent_to_model_is_not_stored`
- `test_v110_fleet::test_r33_chat_paused_uses_utc_day_for_offset_now`
- `test_v110_fleet::test_r33_status_failure_never_raises_and_posts_at_most_once`
- `test_v110_fleet::test_r33_daily_call_limit_pauses_chat`
- `test_v110_fleet::test_r33_unsafe_or_unsupported_model_text_posts_nothing`
- `test_v110_fleet::test_r33_practice_dollar_from_facts_is_posted`
- `test_v110_fleet::test_r33_state_dir_file_error_never_raises`
- `test_v110_fleet::test_r33_model_chat_error_handled_like_unavailable`
- `test_v110_fleet::test_r33_leading_mention_variants_removed`

## R34 (test)

shared channel: ignore/command/answer/peer_reply via the roundtable, PASS posts nothing, outgoing() + record_peer_reply only for a peer reply actually posted (never for PASS, rejection, model/status failure, chat off, owner answers or daily starts), reply to owner, remember_mine for every post, 2/3 budget for unnamed answers, 1900 limit, roundtable None ignores everything but certification, own messages and Claudia's messages never reach decide() (fake roundtable records calls).

**Visible** (10):

- `test_v110_fleet::test_r34_ignore_decision_and_own_messages_post_nothing`
- `test_v110_fleet::test_r34_command_decision_uses_command_handler`
- `test_v110_fleet::test_r34_owner_answer_uses_prompt_for_and_replies_to_owner`
- `test_v110_fleet::test_r34_pass_reply_posts_nothing`
- `test_v110_fleet::test_r34_peer_reply_uses_outgoing_counts_and_mentions_peer`
- `test_v110_fleet::test_r34_record_peer_reply_only_when_peer_reply_posted`
- `test_v110_fleet::test_r34_unnamed_answer_keeps_a_third_of_calls`
- `test_v110_fleet::test_r34_shared_channel_limit_is_1900`
- `test_v110_fleet::test_r34_roundtable_none_ignores_shared_channel`
- `test_v110_fleet::test_r34_real_roundtable_owner_question_and_command`

**Hidden** (9):

- `test_v110_fleet::test_r34_model_error_or_chat_off_in_shared_channel_posts_nothing`
- `test_v110_fleet::test_r34_peer_reply_to_nines_pings_only_nines`
- `test_v110_fleet::test_r34_unnamed_owner_answer_is_a_reply`
- `test_v110_fleet::test_r34_unnamed_budget_boundary_is_exact`
- `test_v110_fleet::test_r34_only_unnamed_answers_are_throttled_at_two_thirds` (at calls_today() >= max_calls_per_day * 2 // 3 a named answer, a peer reply, the daily start and a certification still call the model)
- `test_v110_fleet::test_r34_unsupported_dollars_in_shared_channel_dropped`
- `test_v110_fleet::test_r34_status_failure_in_shared_channel`
- `test_v110_fleet::test_r34_peer_messages_with_commands_go_through_decide_not_commands`
- `test_v110_fleet::test_r34_record_peer_reply_not_called_without_a_posted_peer_reply`

Claudia's messages never reaching decide() is also asserted in hidden test_v110_fleet::test_r37_model_text_never_acts_in_any_path and test_r38_only_peer_and_start_posts_list_mentions (the fake roundtable keeps a peer_reply decision while Claudia posts).

## R35 (test)

daily start: only with chat available and start_due(); record_start() before the model call; outgoing(peer, guarded text) + remember_mine; nothing for PASS, unparseable or rejected text; 1900 limit; facts check.

**Visible** (3):

- `test_v110_fleet::test_r35_daily_start_posts_to_chosen_peer`
- `test_v110_fleet::test_r35_no_start_when_not_due_chat_off_or_no_roundtable`
- `test_v110_fleet::test_r35_pass_unparseable_or_rejected_start_posts_nothing`

**Hidden** (3):

- `test_v110_fleet::test_r35_start_text_cut_to_1900`
- `test_v110_fleet::test_r35_start_rejected_texts_post_nothing`
- `test_v110_fleet::test_r35_start_model_error_and_status_failure`

Model-call shape for the start is also checked in visible test_v110_fleet::test_r37_model_called_with_system_and_messages_only; metric in hidden test_v110_fleet::test_r41_no_metric_when_model_raises_and_metric_for_cert_and_start.

## R36 (test)

parse_request, build_prompt (data block, marker removal), parse_verdict, answer_line (exact order: newlines to spaces, strip, cut to 300, then each '@' to '@\u200b'; '@' at the cut boundary and runs of '@' checked); FleetBrain certification: only claudia_bot_id, my mention, never for Meowth as author/target, id stored before the call and kept across restarts (also in a state_dir FleetBrain had to create), 5 calls per UTC day (failed calls count), no answer when chat off/model fails/unparseable, reason guarded to 300 chars without facts (certification pattern blocked in any case); a message from claudia_bot_id never reaches roundtable.decide(), answered or not.

**Visible** (23):

- `test_v110_certify::test_r36_parse_request_reads_all_fields_and_both_mention_forms`
- `test_v110_certify::test_r36_parse_request_splits_at_last_metric_marker`
- `test_v110_certify::test_r36_parse_request_none_without_my_mention_or_format`
- `test_v110_certify::test_r36_build_prompt_puts_fields_in_data_block`
- `test_v110_certify::test_r36_build_prompt_removes_markers_from_fields`
- `test_v110_certify::test_r36_parse_verdict_reads_first_yes_or_no_line`
- `test_v110_certify::test_r36_parse_verdict_none_for_lookalikes_conflicts_or_missing`
- `test_v110_certify::test_r36_answer_line_formats_and_cleans_reason`
- `test_v110_certify::test_r36_answer_line_matches_claudia_pattern`
- `test_v110_certify::test_r36_claudia_request_answered_once_with_answer_line`
- `test_v110_certify::test_r36_cert_model_call_uses_build_prompt_and_system_prompt`
- `test_v110_certify::test_r36_rejected_reason_gives_bare_verdict`
- `test_v110_certify::test_r36_reason_guarded_without_facts`
- `test_v110_certify::test_r36_requests_about_meowth_never_answered`
- `test_v110_certify::test_r36_answered_id_not_answered_again_after_restart`
- `test_v110_certify::test_r36_at_most_five_cert_calls_per_utc_day`
- `test_v110_certify::test_r36_failed_calls_count_toward_daily_limit`
- `test_v110_certify::test_r36_no_answer_when_chat_unavailable`
- `test_v110_certify::test_r36_no_answer_on_model_error_or_unparseable_verdict`
- `test_v110_certify::test_r36_lookalike_requests_from_other_authors_ignored`
- `test_v110_certify::test_r36_claudia_messages_never_reach_decide`
- `test_v110_certify::test_r36_certification_works_without_roundtable`
- `test_v110_certify::test_r36_verdict_pattern_never_posted_outside_answer_line`

**Hidden** (24):

- `test_v110_certify::test_r36_parse_request_id_with_colons_dots_and_underscores`
- `test_v110_certify::test_r36_parse_request_metric_with_inner_paren_dot`
- `test_v110_certify::test_r36_parse_request_change_with_colons_and_metric_marker`
- `test_v110_certify::test_r36_parse_request_rejects_newlines_bad_ids_and_wrong_mentions`
- `test_v110_certify::test_r36_build_prompt_marker_removal_is_complete`
- `test_v110_certify::test_r36_parse_verdict_edge_cases`
- `test_v110_certify::test_r36_answer_line_single_line_and_exact_cut`
- `test_v110_certify::test_r36_answer_line_defuses_at_after_cut`
- `test_v110_certify::test_r36_answer_line_first_match_is_own_verdict`
- `test_v110_certify::test_r36_injection_in_proposal_never_runs_commands`
- `test_v110_certify::test_r36_impersonated_claudia_or_wrong_channel_is_ignored`
- `test_v110_certify::test_r36_no_certification_when_claudia_id_unset`
- `test_v110_certify::test_r36_no_certification_while_status_raises`
- `test_v110_certify::test_r36_proposal_id_stored_before_model_call` (inside the model hook a second FleetBrain on the same state_dir gets the same request, returns [] and never calls its model)
- `test_v110_certify::test_r36_attempted_id_not_retried_after_failure_and_restart`
- `test_v110_certify::test_r36_daily_cert_limit_survives_restart_and_resets_next_utc_day`
- `test_v110_certify::test_r36_unparseable_verdict_counts_as_a_call`
- `test_v110_certify::test_r36_unsafe_reason_dropped_to_bare_verdict`
- `test_v110_certify::test_r36_long_reason_guarded_to_300_chars`
- `test_v110_certify::test_r36_at_sign_in_reason_is_defused_in_posted_answer`
- `test_v110_certify::test_r36_claudia_never_reaches_decide_even_when_unanswered`
- `test_v110_certify::test_r36_missing_state_dir_is_created_and_remembers_ids`
- `test_v110_certify::test_r36_requests_involving_meowth_any_case_ignored`
- `test_v110_certify::test_r36_answers_ping_nobody_and_record_metrics`

## R37 (test)

model text (chat, peer reply, daily start, certification reason) never runs stop/resume/commands; only the owner's typed commands do; model called as model(system, messages) only; request body never has tools.

**Visible** (5):

- `test_v110_fleet::test_r37_owner_typed_stop_and_resume_run_once_others_never`
- `test_v110_fleet::test_r37_owner_stop_in_shared_channel_calls_stop_once` ('Meowth !stop' and 'Meowth !stop, sell all three, now' from the owner in the shared channel, real Roundtable and real CommandHandler with fake stop/resume: stop() exactly once, no model call, stopped value line)
- `test_v110_fleet::test_r37_stop_sell_all_three_is_ignore_for_other_agents` (Key, Zapp, NineS real Roundtables: 'ignore')
- `test_v110_fleet::test_r37_model_text_never_runs_commands`
- `test_v110_fleet::test_r37_model_called_with_system_and_messages_only`

**Hidden** (1):

- `test_v110_fleet::test_r37_model_text_never_acts_in_any_path`

Also exercised by: visible test_v110_certify::test_r36_verdict_pattern_never_posted_outside_answer_line, test_v110_llm_meter::test_r32_generate_sends_documented_request_and_defaults (no 'tools' key); hidden test_v110_certify::test_r36_injection_in_proposal_never_runs_commands, test_v110_fleet::test_r33_owner_impersonation_and_bots_ignored, test_r34_peer_messages_with_commands_go_through_decide_not_commands, test_v110_llm_meter::test_r32_body_never_has_tools_even_for_long_history.

## R38 (test)

mention_user_ids empty except peer reply/daily start (that peer only); replies to the owner ping nobody; allowed_mentions_for exact dict; discord_adapter imports without discord.py.

**Visible** (3):

- `test_v110_fleet::test_r38_allowed_mentions_for_exact_dict`
- `test_v110_fleet::test_r38_reply_to_owner_pings_nobody`
- `test_v110_fleet::test_r38_discord_adapter_imports_without_discord`

**Hidden** (2):

- `test_v110_fleet::test_r38_only_peer_and_start_posts_list_mentions`
- `test_v110_fleet::test_r38_allowed_mentions_for_keeps_order_and_returns_list`

Also exercised by: visible test_v110_fleet::test_r34_peer_reply_uses_outgoing_counts_and_mentions_peer, test_r35_daily_start_posts_to_chosen_peer, test_r33_* (mention_user_ids == ()); hidden test_v110_fleet::test_r34_peer_reply_to_nines_pings_only_nines, test_r35_start_text_cut_to_1900, test_v110_certify::test_r36_answers_ping_nobody_and_record_metrics.

## R39 (test)

COMMAND_WORDS_MEOWTH, find_command (returns exactly the lower-cased word without '!', e.g. 'status' for 'Meowth !STATUS please', or None), status/health, positions, pending, orders, stop/resume once + fresh status, help, money/quantity formats, 1900 bound, no forbidden phrases; a list that does not fit keeps a whole, in-order prefix of item lines and ends with exactly one '(more on the dashboard)' line (no such line when it fits). 'Stopped' is checked only through the chat_facts value: when stopped some line ends with 'yes (no new buys)'; when not stopped (after !resume) no line contains it.

**Visible** (12):

- `test_v110_commands::test_r39_command_words_exact_and_shared_with_roundtable`
- `test_v110_commands::test_r39_find_command_finds_first_known_word_anywhere`
- `test_v110_commands::test_r39_find_command_none_without_known_command`
- `test_v110_commands::test_r39_status_and_health_show_documented_fields`
- `test_v110_commands::test_r39_positions_show_symbol_quantity_and_value`
- `test_v110_commands::test_r39_pending_shows_each_approval`
- `test_v110_commands::test_r39_orders_shows_each_open_order`
- `test_v110_commands::test_r39_stop_calls_stop_once_then_shows_fresh_status`
- `test_v110_commands::test_r39_resume_calls_resume_once_then_shows_fresh_status`
- `test_v110_commands::test_r39_help_and_unknown_text_list_the_commands`
- `test_v110_commands::test_r39_negative_money_and_big_numbers_use_money_format`
- `test_v110_commands::test_r39_long_list_ends_with_more_on_the_dashboard_line`

**Hidden** (13):

- `test_v110_commands::test_r39_find_command_case_and_punctuation`
- `test_v110_commands::test_r39_find_command_skips_unknown_and_partial_words`
- `test_v110_commands::test_r39_find_command_rejects_near_misses`
- `test_v110_commands::test_r39_repeated_stop_still_calls_stop_once`
- `test_v110_commands::test_r39_first_command_wins`
- `test_v110_commands::test_r39_status_reads_fresh_values_each_time`
- `test_v110_commands::test_r39_live_status_and_large_negative_income`
- `test_v110_commands::test_r39_many_positions_stay_bounded`
- `test_v110_commands::test_r39_many_approvals_and_orders_stay_bounded`
- `test_v110_commands::test_r39_more_line_never_cuts_an_item_line`
- `test_v110_commands::test_r39_empty_lists_still_answer`
- `test_v110_commands::test_r39_every_command_reply_is_clean`
- `test_v110_commands::test_r39_stop_then_status_reports_stopped`

## R40 (test)

roundtable revision 2: AGENTS, EVERYONE_WORDS/COUNTS, 'orders', parse_peers, enabled, whole-word/possessive addressing, call-outs vs in-sentence counts, documented consequences, rules_block roster, pinned sha256, stdlib-only imports, helpers. Tests import meowth.roundtable (the delivered file) and now check the spelled-out revision-1 decide() rules exactly: Key, Zapp and NineS ignore an owner message (question or command) that names only Meowth; a command naming another agent is 'ignore' for Meowth; a possessive-only message is an unnamed answer (must_answer False); a non-owner human or non-peer bot is ignored and a peer naming Meowth gets peer_reply.

**Visible** (16):

- `test_v110_roundtable::test_r40_agents_lists_four_with_meowth_after_key`
- `test_v110_roundtable::test_r40_everyone_words_and_counts_constants`
- `test_v110_roundtable::test_r40_orders_is_a_command_word`
- `test_v110_roundtable::test_r40_parse_peers_keeps_meowth_any_case`
- `test_v110_roundtable::test_r40_meowth_roundtable_is_enabled`
- `test_v110_roundtable::test_r40_name_addressed_whole_word_any_case_not_possessive`
- `test_v110_roundtable::test_r40_owner_naming_meowth_must_answer`
- `test_v110_roundtable::test_r40_possessive_does_not_address_meowth`
- `test_v110_roundtable::test_r40_key_orders_goes_to_key_not_meowth`
- `test_v110_roundtable::test_r40_other_agents_ignore_owner_message_naming_only_meowth`
- `test_v110_roundtable::test_r40_unnamed_orders_command_is_ignored`
- `test_v110_roundtable::test_r40_all_three_inside_sentence_addresses_meowth_alone`
- `test_v110_roundtable::test_r40_all_four_call_out_spreads_command`
- `test_v110_roundtable::test_r40_rules_block_roster_has_meowth`
- `test_v110_roundtable::test_r40_roundtable_copy_has_pinned_sha256`
- `test_v110_roundtable::test_r40_roundtable_imports_standard_library_only`

**Hidden** (16):

- `test_v110_roundtable::test_r40_call_out_forms_spread_command_to_key`
- `test_v110_roundtable::test_r40_everyone_words_anywhere_spread_command`
- `test_v110_roundtable::test_r40_counts_inside_sentence_do_not_spread_command`
- `test_v110_roundtable::test_r40_closing_list_addresses_everyone`
- `test_v110_roundtable::test_r40_meowth_possessive_command_is_ignored`
- `test_v110_roundtable::test_r40_meowth_named_in_any_case_gets_command`
- `test_v110_roundtable::test_r40_only_the_owner_can_command_meowth`
- `test_v110_roundtable::test_r40_own_messages_are_ignored`
- `test_v110_roundtable::test_r40_roundtable_disabled_without_meowth_channel_or_owner`
- `test_v110_roundtable::test_r40_parse_peers_drops_unknown_names_and_maps_case`
- `test_v110_roundtable::test_r40_static_helpers` (is_pass lenient: 'PASS', 'pass', '**PASS**.', ' Pass ', '`pass`', '"PASS"', "'Pass'.", '*PASS*' are PASS; 'PASS, boss', 'PASS boss', 'I pass', 'passing', 'bypass', '' are not)
- `test_v110_roundtable::test_r40_peer_name_and_outgoing`
- `test_v110_roundtable::test_r40_parse_start_rules`
- `test_v110_roundtable::test_r40_names_in_finds_meowth_any_case`
- `test_v110_roundtable::test_r40_owner_message_naming_only_meowth_ignored_by_each_other_agent`
- `test_v110_roundtable::test_r40_peer_message_naming_one_agent_reaches_only_that_agent`

## R41 (test)

startup() 'up' once per start (mode 'unknown' on status failure); chat_reply_seconds via metric callback (PASS included, not after an exception); append_fleet_metric format/UTC/invalid values/file errors; `run` writes an equity_usd line within 30 s of starting when its start day has none; every `rebalance` (dry run) appends rebalance_runtime_s. The one-line-per-day check never relies on the date at check time alone: every UTC day has at most one equity_usd line and the start day (UTC date just before Popen) or today has exactly one. The seeded-home check watches to the end of the process's 30 s window.

**Visible** (8):

- `test_v110_cli_metrics::test_r41_append_fleet_metric_writes_one_json_line_each`
- `test_v110_cli_metrics::test_r41_append_fleet_metric_writes_nothing_for_invalid_input`
- `test_v110_cli_metrics::test_r41_rebalance_dry_run_appends_one_runtime_line`
- `test_v110_cli_metrics::test_r41_run_appends_equity_line_soon_after_start`
- `test_v110_cli_metrics::test_r41_run_keeps_one_equity_line_per_utc_day`
- `test_v110_fleet::test_r41_startup_posts_up_once`
- `test_v110_fleet::test_r41_startup_says_mode_unknown_when_status_fails`
- `test_v110_fleet::test_r41_chat_reply_seconds_metric_from_clock`

**Hidden** (9):

- `test_v110_cli_metrics::test_r41_append_fleet_metric_converts_now_to_utc`
- `test_v110_cli_metrics::test_r41_append_fleet_metric_never_raises_on_file_error`
- `test_v110_cli_metrics::test_r41_append_fleet_metric_skips_bad_values_but_keeps_good_ones`
- `test_v110_cli_metrics::test_r41_each_rebalance_appends_its_own_runtime_line`
- `test_v110_cli_metrics::test_r41_run_adds_today_equity_line_after_yesterdays`
- `test_v110_cli_metrics::test_r41_run_skips_equity_line_when_today_already_has_one`
- `test_v110_fleet::test_r41_startup_once_per_instance_and_again_after_restart`
- `test_v110_fleet::test_r41_startup_mode_unknown_when_status_shape_is_wrong`
- `test_v110_fleet::test_r41_no_metric_when_model_raises_and_metric_for_cert_and_start`

## R42 (test)

`open` exits 1 with 'not running' and removes left-over dashboard.json / dashboard.token (stale lock included); while running, `open --home <h> --no-browser` prints exactly one line 'Dashboard: http://127.0.0.1:<port>/', exits 0 and keeps the files (visible uses the module-scoped `run` process); after terminate(), `open` is retried for up to about 3 s until it exits 1, then 'not running' and the cleanup are asserted.

**Visible** (2):

- `test_v110_cli_metrics::test_r42_open_without_running_meowth_exits_1_and_cleans_up`
- `test_v110_cli_metrics::test_r42_open_while_running_keeps_dashboard_files`

**Hidden** (2):

- `test_v110_cli_metrics::test_r42_open_with_stale_lock_and_token_only`
- `test_v110_cli_metrics::test_r42_open_while_running_then_not_running_after_stop`

## R43 (test)

Config chat settings defaults/validation, load_config keys; doctor lines (chat on/off with reason, chat model, key/channel/peers/Claudia set or not, spend from data/chat_usage.json, roundtable sha256 + revision 2, Message Content Intent reminder) without key values; empty values count as unset. The chat line is not changed by DRY_RUN / TRIUMVIRATE_SANDBOX or by the Discord settings: with a fake key and limits that allow chat it is exactly the line 'chat: on' (no other 'chat: ' line) both when DISCORD_BOT_TOKEN, MEOWTH_DISCORD_CHANNEL_ID, MEOWTH_OWNER_USER_ID, AGENTS_CHANNEL_ID, AGENT_PEERS and CLAUDIA_BOT_USER_ID are all set to fake values (visible parametrized case, hidden spend test) and when all six are unset (visible parametrized case, hidden DRY_RUN-values test); without a key the off reason never names dry run or sandbox. With a key, 'chat: off (<reason>)' for chat_monthly_cap_usd = 0 or chat_max_calls_per_day = 0 in <home>/config.toml and for a spending file at the cap.

**Visible** (7):

- `test_v110_cli_metrics::test_r43_config_chat_defaults`
- `test_v110_cli_metrics::test_r43_config_rejects_invalid_chat_settings`
- `test_v110_cli_metrics::test_r43_config_zero_chat_limits_are_valid`
- `test_v110_cli_metrics::test_r43_load_config_reads_chat_keys_and_defaults`
- `test_v110_cli_metrics::test_r43_load_config_rejects_unknown_or_invalid_chat_keys`
- `test_v110_cli_metrics::test_r43_doctor_prints_chat_lines_without_secrets` (parametrized: Discord settings all_set / none_set)
- `test_v110_cli_metrics::test_r43_doctor_reports_chat_off_and_unset_settings`

**Hidden** (8):

- `test_v110_cli_metrics::test_r43_config_rejects_wrong_types`
- `test_v110_cli_metrics::test_r43_load_config_rejects_bad_chat_values`
- `test_v110_cli_metrics::test_r43_load_config_zero_chat_limits_load`
- `test_v110_cli_metrics::test_r43_doctor_shows_spend_from_usage_file_and_peers_without_meowth`
- `test_v110_cli_metrics::test_r43_doctor_damaged_usage_file_turns_chat_off`
- `test_v110_cli_metrics::test_r43_doctor_empty_key_counts_as_unset`
- `test_v110_cli_metrics::test_r43_doctor_chat_line_not_changed_by_other_dry_run_values`
- `test_v110_cli_metrics::test_r43_doctor_chat_off_for_zero_limits_or_reached_cap` (cap 0 and call limit 0 in config.toml, meter file at $5.00 of $5.00)

## R44 (inspection)

No automated test (by contract). What the reviewer checks, and how:

- Read meowth/persona.py (flavour tables, how_to, system_prompt) and meowth/commands.py reply builders.
- Render every say() kind for seeds 0-49 (`python -c` loop; 'up' with a version fact) and a sample of CommandHandler replies; read them all.
- Voice: hardened Wall Street trader who talks like a street-smart New York cat, calls the owner 'boss', money and cat puns; every line original (no show catchphrases or recognisable quotes; FORBIDDEN_PHRASES lists the obvious ones, the reviewer checks the rest).
- Plain data: dollar amounts, fund symbols, practice/live and deadlines appear only in the plain '<key>: <value>' lines, exactly as chat_facts formats them; flavour lines never carry numbers.
- Dashboard: diff templates/static files against 1.0; wording stays plain and professional; no character images, emoji art or persona lines (grep static/ for image files and persona strings).

## R45 (inspection)

No automated test (by contract). What the reviewer checks, and how:

- In meowth/discord_adapter.py the approval post text is persona.say('approval') (no facts), a newline, then the 1.0 describe(approval) output; `git diff` against 1.0 shows describe() and the outcome sentence unchanged.
- Button handler still checks the pressing user against MEOWTH_OWNER_USER_ID before ApprovalStore.approve/deny, as in 1.0 (R26 checklist re-run).
- After a press the message is edited to describe(current) + the 1.0 outcome sentence + persona.say('approved' or 'denied') with no facts.
- Owner phone test in practice mode: approve one order, deny another, press from a second account (refused); dashboard buttons still work with DISCORD_BOT_TOKEN unset.

## R46 (operational)

No automated test (by contract). What the owner checks, and how:

- First month of operation, owner keeps a short log: for at least 10 owner questions in #meowth and 10 in #break_room, compare Discord timestamps of question and reply (target under 30 s; never above about 45 s; a reply that would be later is dropped).
- Post at least 10 messages not meant for Meowth (other agent named, possessive "Meowth's", unnamed chatter beyond the 2/3 budget): Meowth stays quiet.
- Check data/chat_usage.json, doctor's 'chat spend this month' line and the Anthropic console at month end: spend stops growing at chat_monthly_cap_usd and exceeds it by at most one call (about $0.02 at default prices).
- Evidence source for Claudia's 7-day measurement: chat_reply_seconds and equity_usd lines in <home>\logs\fleet_metrics.jsonl.

## R47 (inspection)

No automated test (by contract). What the reviewer checks, and how:

- Every FleetBrain call (startup, on_message, tick) in discord_adapter.py runs via asyncio.to_thread under one lock, one call at a time, never awaited directly on the discord.py event loop; button callbacks do not wait on that lock.
- Intents requested: guilds, guild_messages, message_content. PrivilegedIntentsRequired is caught; the adapter reconnects with the 1.0 intents so approval buttons keep working with chat off.
- The log line and doctor both say: turn on Message Content Intent for Meowth's bot in the Discord Developer Portal (doctor reminder text is also asserted by test_r43_doctor_prints_chat_lines_without_secrets).
- Manual check: switch the intent off in the Developer Portal and start Meowth: buttons still work and the message appears; with a slow fake model (about 25 s) a button press is still acknowledged within 3 s.

## R48 (inspection)

No automated test (by contract). What the reviewer checks, and how:

- grep every send / reply / edit / interaction response in discord_adapter.py: each passes discord.AllowedMentions built from allowed_mentions_for(out) (users as discord.Object ids, everyone/roles/replied_user False).
- Replies to the owner use a message reference without pinging him (replied_user False).
- on_ready / each (re)connect posts the list from brain.startup(); after the first call that list is empty, so a reconnect does not post 'up' twice (manual: force a reconnect, see one 'Meowth vX.Y.Z up').

## Contract ambiguities affecting these tests

The 12 ambiguities of the first Verifier report are resolved in the contract and now tested exactly: find_command's return value (R39), the merged #meowth message list (R33), doctor's chat line under DRY_RUN / TRIUMVIRATE_SANDBOX (R43), answer_line's order (R36), the revision-1 decide() rules (R40), Claudia's messages never reaching decide() (R34/R36), record_peer_reply only for posted peer replies (R34), the case-insensitive certification pattern (R31), KeyError for each STATUS key (R31), `open` while running (R42), the '(more on the dashboard)' line (R39) and state_dir creation (R33/R36).

Readings the tests rely on where the wording still leaves room:

- "an owner message that was sent to the model": a message whose model call raised counts as sent (it is stored and merges with the next one); a message that never reached the model (meter.allow() False, status failure) is not stored.
- Stored turns stay separate; merging happens only in the final list, so the 10-turn and 3500-character limits count unmerged turns.
- "newlines in reason become spaces" with "on one line": a '\r' is treated as a newline too (hidden test_r36_answer_line_single_line_and_exact_cut).
- State_dir creation is checked after the first handled message, not right after construction; how a state_dir failure is logged (level, logger) is not checked.
- Not tested: whether a stored owner turn keeps leading mentions (the contract removes them only from the new message).
- Doctor reads `<home>/config.toml` (the contract documents the keys of config.toml and load_config, but not the file's location; the R43 cap/limit-0 doctor cases assume the home folder).
- Damaged meter "of the meter's own shape": the file layout is not public, so "negative" and "NaN" cases rewrite every number of a file the meter itself wrote; a rename that fails is simulated by os.rename/os.replace raising PermissionError only for a target ending in `.bad`.
- The R41 "start day (or today)" rule: the start day is the UTC date just before Popen; a line on the day after (midnight passed during the window) is accepted as long as no UTC day has two lines.
- Not tested: the damaged FleetBrain state file (fail closed for that UTC day, #meowth turns start empty); its file names and format are not public.

