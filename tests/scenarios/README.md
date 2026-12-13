# AXS 1 scenarios

Run from the repository root:

```
python -m unittest discover -s tests/scenarios -t .
```

Set `AXS_SCENARIOS_SKIP_SLOW=1` to skip the five slow scenarios listed below. The suite needs Python 3.11 or later and nothing outside the standard library. Each scenario runs the real command, `python -m axs`, in a subprocess with `PYTHONPATH` set to the repository's `src` (computed from the location of `harness.py`), so the runner itself needs no `PYTHONPATH`. The generated wrapper `bin/<name>` is always run with no `PYTHONPATH` and no `AXS_ENROLLMENT` in its environment (Appendix A). With `AXS_SCENARIOS_INSTALLED=1` the suite sets no `PYTHONPATH` and runs the `axs` installed in the interpreter that runs it; it refuses to start while `src` is present, so the CI job `package` moves `src` away first and the run exercises the built wheel alone.

The suite was written from `spec/AXS-1.md` and `spec/vocabulary.json` alone, and follows the rulings since written into the specification. What is still open is in [`AMBIGUITIES.md`](AMBIGUITIES.md).

## What every scenario does

- Builds a fresh commons in its own temporary folder and removes the folder at the end. The largest scenario (the 8 MiB artifact) holds about 25 MiB while it runs.
- Checks the exit status of every call. Successful `read RECORD --body` output is compared byte for byte. An incomplete submit reply is checked by its exit 74, diagnostic and admitted record. For other replies, `harness.Reply` checks one UTF-8 JSON object ending in a newline and matching the exit status (section 10, G13).
- Compares `journal.position` and `journal.hash` from `axs status` before and after every refusal it provokes (`refuse`, `refuse_submit`, `refuse_op`: G8) and every read it claims writes nothing (`unchanged`: G9).
- Runs `axs audit --artifacts` in `tearDown` on every commons it built and fails if the audit does not pass, unless the scenario damaged that commons on purpose (`self.damage(commons)`).
- Checks each reply against the members section 6 shows, with their types (`check_*` in `harness.py`): for example a record without causes has its own id as exchange, and `answered_by` and `answer` appear exactly for requests and questions. It never checks the wording of a refusal.

## Modules

| Module | Tests | What it proves |
|---|---:|---|
| `test_g01_exact_recipients` | 11 | G1: a record reaches exactly the named recipients, in worklist, whoami, status and watch. |
| `test_g02_immutable_records` | 14 | G2: same id and bytes return the original admission; other bytes are `id_conflict`; fingerprints are SHA-256 of RFC 8785 bytes. |
| `test_g03_g04_durability_and_resubmission` | 16 | G3, G4 and G8 cover process death around commit, canonical drafts, resubmission, unknown drafts, a busy store and failed cleanup after admission or refusal. |
| `test_resubmit_hand_written_drafts` | 13 | Sections 4.2, 6.1: `resubmit` reads a draft strictly: non-canonical bytes, duplicate member, number, nesting, id, author, exchange, ref size. |
| `test_g05_causes_and_exchanges` | 12 | G5: an exchange is named by its opening record's id; first-cause inheritance; causes from two exchanges; unknown and self causes; no `--exchange`. |
| `test_g06_kinds_and_answers` | 24 | G6: the result and correction rules; open and answered per recipient in receipt, pending, whoami and status; `corrected_by`. |
| `test_g07_lifecycle` | 23 | G7: admitted, presented, received per recipient with 1, 2 and 16 recipients; worklist order, `--limit`, `remaining`; `receive` all-or-nothing, in the order given. |
| `test_receive_recovery` | 1 | An interrupted batch receive rolls back; retry receives both records in one journal event. |
| `test_submit_order_of_checks` | 22 | Section 6.1: enrollment precedes body-file refusals; file checks precede record form; unreadable files fail; with several defects, the earliest check's code wins. |
| `test_g08_refusals_change_nothing` | 23 | G8: each refusal code provoked with the journal head compared; refusals counted beside the journal; the suite provokes every code. |
| `test_g09_reading_writes_nothing` | 14 | G9: every read-only command of section 9 leaves the journal head where it was. |
| `test_g10_journal` | 7 | G10 covers positions, event hashes, agreement between status and audit, and the events written when setting or removing a signal command twice. |
| `test_g10_audit_plants` | 5 | G10, G2: black-box plants (artifact byte, deleted artifact, body bytes, head hash) fail the audit; a changed artifact fails `get` with `file_error`. |
| `test_plants_schema_aware` | 4 | G3, G7, G10: plants that need table names, discovered read-only; skipped with a reason when not found. |
| `test_g11_form_limits` | 24 | G11 and section 4.1 cover bodies of 65,536/65,537 bytes, the 262,144-byte page bound, multi-byte boundary, blank, NUL, not UTF-8; 16/17 recipients, causes; 8/9 refs; duplicates; three body ways; `--id` form. |
| `test_g11_capacity` | 2 | G11: 256 unreceived per recipient, the 257th refused, receiving frees one; one full recipient among two. |
| `test_g12_signal` | 14 | G12 covers the fixed text, each outcome, failed launches, a blocked outcome write and the one-minute limit after an intent. |
| `test_g13_endings_and_usage` | 11 | G13 covers lost output (74), usage (64) for missing enrollment or commons, unknown command or option; two-space JSON output; `commons_unavailable` failures. |
| `test_labels` | 8 | Labels `<name>-<N>`, gapless per author, accepted wherever `RECORD` is; hyphenated names; an upper-case UUID is a label. |
| `test_artifacts` | 19 | Section 7: put/get with digest, duplicates, `unknown_file` versus `invalid_argument` names, links not followed, 8 MiB limit, refs and their size. |
| `test_operator` | 19 | Section 6.2: `init` (absent, empty, non-empty, name pattern), `enroll` (files, modes, names, `unspecified` runtime), `set-signal`, `status` counts and `last_read_ms`. |
| `test_enrollment` | 19 | Section 3.4: flag, environment and wrapper; altered, foreign, unreadable or ill-formed enrollments refuse participant commands, including `resubmit` with a kept draft. An unproven file is refused before the store opens. The whole file must fit in 4,096 bytes. |
| `test_draft_before_enrollment` | 4 | A submit without causes makes a draft before the store checks enrollment. An interruption can leave it for an enrolled caller to resubmit. |
| `test_await_watch` | 17 | `await` and `watch`: at once, during the wait, at the deadline (exit 1), `--seconds` 0 and 600, no writes, `--until answered` needs a question. |
| `test_read` | 15 | `read RECORD`, byte-exact extraction, combined filters, exchange and since paging; omitted limit equals explicit 64 and differs from 63; `next`, `more` and `--all` visibility. |
| `test_concurrency` | 2 | 8 processes x 25 submissions; concurrent worklist and receive while another participant submits. |
| `test_command_shapes` | 22 | Every command's success shape, member by member. |
| `test_kept_drafts` | 6 | G4 and R23 cover discard before and after admission, unreadable files, conflicting bytes, causes and changes to `@all`. |
| **Total** | **367** | |

## Guarantees

| Guarantee | Covered by |
|---|---|
| G1 exact recipients | `test_g01_exact_recipients` (all); `check_worklist` asserts the caller is a recipient of every item it is shown; `test_await_watch.Watch.test_record_for_another_participant_does_not_end_the_wait`; `test_operator.Enroll.test_enroll_at_any_time_after_records_exist` |
| G2 immutable records | `test_g02_immutable_records` (all); `test_g11_form_limits.Body.test_three_ways_to_give_a_body_make_the_same_record`; `test_resubmit_hand_written_drafts.test_canonical_draft_is_admitted_with_the_files_hash_as_fingerprint`; `test_g11_capacity` (duplicate beats capacity); `test_g10_audit_plants.test_changed_record_body_in_the_store_fails_the_audit` |
| G3 durable before success | `test_g03_g04_durability_and_resubmission.DurableBeforeSuccess` (3); `test_labels.test_refusals_duplicates_and_killed_attempts_use_no_label`; planted: `test_plants_schema_aware.test_record_without_its_admission_event_fails_the_audit` |
| G4 safe resubmission | `test_g03_g04_durability_and_resubmission.SafeResubmission` (13), `test_resubmit_hand_written_drafts` (all) and the two interruption cases in `test_draft_before_enrollment` |
| G5 causes come first | `test_g05_causes_and_exchanges` (all); `test_submit_order_of_checks` (cause cases) |
| G6 answers answer | `test_g06_kinds_and_answers` (all); `test_submit_order_of_checks.test_kind_rule_before_refs` |
| G7 presentation, then reception | `test_g07_lifecycle` (all); `check_receipt` orders positions in every receipt; `test_plants_schema_aware.test_deleted_row_of_each_derived_table_fails_the_audit` (presentation rows) |
| G8 a refusal changes nothing | `test_g08_refusals_change_nothing` (all), `SafeResubmission.test_refusal_survives_a_draft_that_cannot_be_removed` and every refusal checked through `refuse*` |
| G9 reading writes nothing | `test_g09_reading_writes_nothing` (all); `unchanged` in `test_await_watch`, `test_g07_lifecycle`, `test_artifacts`, `test_operator` |
| G10 one journal | `test_g10_journal` (all); `test_g10_audit_plants` (all); `test_plants_schema_aware` (all); the closing audit of every scenario |
| G11 bounded | `test_g11_form_limits` (all); `test_g11_capacity` (both); `test_artifacts.Limit.test_8_mib_is_accepted_and_one_byte_more_is_refused` |
| G12 a signal is only a signal | `test_g12_signal` (all) |
| G13 five endings | Every call through `harness.Reply.check_ending`, including exit 4 in `test_g12_signal.Signal.test_busy_outcome_leaves_intent_without_a_signal_receipt`. See also `test_g13_endings_and_usage`, the locked submit in `test_g03_g04_durability_and_resubmission` and the audit failures in `test_g10_audit_plants`. |

## Refusal codes

| Code | Provoked in |
|---|---|
| `not_enrolled` | `test_enrollment.NotEnrolled` (13), `test_g08_refusals_change_nothing.EachRefusal.test_not_enrolled`, `test_submit_order_of_checks.test_enrollment_before_form` and both altered-key cases in `test_draft_before_enrollment` |
| `invalid_record` | `test_g11_form_limits` (body, recipients, causes, refs, kind, id); `test_resubmit_hand_written_drafts` (10); `test_submit_order_of_checks.test_form_before_an_existing_id`; `test_g08...test_invalid_record` |
| `invalid_argument` | `test_operator` (participant names, commons names, signal commands); `test_g08...test_invalid_argument`; `test_g07_lifecycle.Worklist.test_limit_outside_1_to_64_is_refused_invalid_argument`; `test_await_watch` (seconds, `--until answered`); `test_artifacts.Files` (names outside the pattern) |
| `id_conflict` | `test_g02_immutable_records` (6); `test_submit_order_of_checks.test_existing_id_before_recipients_and_causes`; `test_g08...test_id_conflict` |
| `unknown_recipient` | `test_g08...test_unknown_recipient`, `test_submit_order_of_checks.test_unknown_recipient_before_causes`, `test_unknown_recipient_before_self_addressed`, `test_g03_g04...test_refused_submission_leaves_no_draft`, `test_refusal_survives_a_draft_that_cannot_be_removed` |
| `self_addressed` | `test_g08...test_self_addressed`; `test_submit_order_of_checks.test_self_addressed_before_causes` |
| `unknown_cause` | `test_g05_causes_and_exchanges.CausesComeFirst` (4); `test_submit_order_of_checks.test_unknown_cause_before_exchange_mismatch` |
| `exchange_mismatch` | `test_g05_causes_and_exchanges.Exchanges.test_causes_from_two_exchanges_are_refused_exchange_mismatch`; `test_g08...test_exchange_mismatch`; `test_submit_order_of_checks.test_causes_before_the_kind_rule` |
| `nothing_to_answer` | `test_g06_kinds_and_answers.ResultRule` (4); `test_submit_order_of_checks.test_kind_rule_before_refs` |
| `nothing_to_correct` | `test_g06_kinds_and_answers.CorrectionRule` (2); `test_submit_order_of_checks.test_kind_rule_before_refs` |
| `unknown_artifact` | `test_artifacts` (get, foreign digest, unknown ref); `test_resubmit_hand_written_drafts.test_ref_stating_another_size_is_refused_unknown_artifact`; `test_g08...test_unknown_artifact`; `test_g11_capacity` (refs before capacity) |
| `capacity_exhausted` | `test_g11_capacity` (both) |
| `unknown_record` | `test_g07_lifecycle.ReceiveIsAllOrNothing` (order of checks); `test_labels.test_unknown_labels_and_ids_are_refused_unknown_record`; `test_read` (record and exchange); `test_await_watch.Await.test_unknown_record_is_refused_unknown_record` |
| `not_a_recipient` | `test_g07_lifecycle.ReceiveIsAllOrNothing` (4); `test_g08...test_not_a_recipient` |
| `not_presented` | `test_g07_lifecycle` (6); `test_await_watch.Watch.test_watch_presents_nothing` |
| `unknown_draft` | `test_g03_g04_durability_and_resubmission.SafeResubmission` (4) |
| `unknown_participant` | `test_g08...test_unknown_participant`; `test_g12_signal.Signal.test_signal_to_an_unknown_participant_is_refused_unknown_participant` |
| `name_taken` | `test_operator.Enroll.test_name_taken_is_refused`; `test_g08...test_name_taken` |
| `artifact_too_large` | `test_artifacts.Limit.test_8_mib_is_accepted_and_one_byte_more_is_refused` |
| `unknown_file` | `test_artifacts.Files` (3); `test_g11_form_limits.Body.test_body_file_is_read_from_the_outgoing_folder_only`; `test_g08...test_unknown_file` |
| `signal_unsupported` | `test_g12_signal.Signal` (2); `test_g08...test_signal_unsupported` |
| `signal_too_soon` | `test_g12_signal.Signal` (3, after a queued signal, a failed signal or a blocked outcome write), `test_g08...test_signal_too_soon` |
| `commons_exists` | `test_operator.Init` (2); `test_g08...test_commons_exists` |

`test_g08_refusals_change_nothing.SuiteCoverage.test_suite_provokes_every_refusal_code` fails if a code of the vocabulary appears in no scenario.

The scenarios reach `audit_failed` in `test_g10_audit_plants`, `commons_unavailable` in `test_g13_endings_and_usage.Failures` and `file_error` when fetching a damaged artifact. `test_kept_drafts` reaches `draft_error` with unreadable files when permissions are enforced. These scenarios have no trigger for `storage_error` or `unsupported_platform`.

A write lock produces two different `storage_busy` replies. Before submission it gives exit 3 with a kept draft. After a signal intent it gives exit 4 with unknown commitment. The signal scenario holds the command open, takes the lock, records the journal head and lets the command finish. The recorded nonce and the previous hash let the test reconstruct the intent event. Status and audit show the new head but give no receipt for that nonce. An immediate repeat must run nothing and leave the head unchanged.

## When a draft outlives its outcome

Two scenarios hold a SQLite writer lock until `submit` creates its draft. They remove write permission from the draft's directory before releasing the lock. This isolates removal from creation. The scenarios require a user subject to directory permissions and skip for root.

Both commands leave the same bytes listed and report the cleanup problem on standard error. After write access returns, `resubmit` returns the original admission as a duplicate or repeats the refusal while the recipient remains unknown. Either retry removes the file without advancing the journal. These cases cover a live filesystem permission failure. They make no claim about a crash or power loss.

## A draft before the enrollment check

For a fresh, unused ID, the scenario holds a SQLite writer lock from outside the command with `BEGIN IMMEDIATE`. It starts its own `submit` child with no causes. The lock keeps the child from entering the transaction that checks the enrollment against the store. This test depends on that ordering. If the locking strategy changes, revisit the observation point.

The parent waits up to five seconds for the draft file, checking for early child exit in intervals of at most 25 ms. As soon as the file appears it either releases the lock or kills only its own child while holding the lock. It allows ten seconds for exit and the same limit for cleanup.

| Enrollment | Release the lock | Interrupt the child |
|---|---|---|
| Valid | One admission, draft removed | Draft listed, enrolled retry admits once |
| Altered key | `not_enrolled`, draft removed | Draft listed, altered retry refused with bytes intact, enrolled retry admits once |

This checks process interruption only. It cannot establish who created a listed draft, whether a sync completed, or what happens during power loss, discard or an ID collision.

## Slow scenarios

Marked with `@slow` and skipped when `AXS_SCENARIOS_SKIP_SLOW=1`:

- `test_g11_capacity.Capacity.test_256_unreceived_are_admitted_the_257th_refused_and_receiving_one_frees_one` (256 admissions, eight processes at a time)
- `test_g11_capacity.Capacity.test_a_full_recipient_refuses_a_record_to_two_but_not_one_to_the_other` (the same)
- `test_g12_signal.Signal.test_busy_outcome_leaves_intent_without_a_signal_receipt` (10 seconds for the outcome write lock)
- `test_g12_signal.Signal.test_command_running_past_the_limit_gives_unknown` (30 seconds, the signal limit)
- `test_g03_g04_durability_and_resubmission.SafeResubmission.test_failure_while_the_store_is_locked_keeps_the_draft` (at least 10 seconds with the lock held continuously; a 60-second subprocess timeout guards against a hang)

Not marked but longer than most: `test_concurrency` (260 submissions), `test_read` paging (66 or more admissions in two tests) and `test_g07_lifecycle.Worklist.test_limit_of_64_returns_64` (66 admissions).
