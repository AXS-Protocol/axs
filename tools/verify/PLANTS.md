# Plant table

The first run on tree `5090ff9e443512c26f73e8e221954c4f9d3e2742` was void before any defect was tested. The baseline copy omitted the Codex plugin catalogue in `.agents`, so `test_codex_plugin_works_without_the_checkout_hook` failed. The repeat below includes that directory.

Tree: `62d212552bc39c43e61f324eac10fbfc0c534ee8`. Python 3.14.10 on Darwin arm64.
Ran 2026-12-13T21:26:56Z, 38 plants, 5 at a time, 3430 s.

Baseline: judge all rows PASS; suites both suites OK.

| Plant | Module | Defect | Judge | Suites |
|---|---|---|---|---|
| P01 | rules.py | self-addressed records are admitted | CAUGHT (G1,R) | CAUGHT (unit: FAIL tests.unit.test_rules.Admissions.test_single_refusals and 2 more) |
| P02 | rules.py | causes from two exchanges are admitted | CAUGHT (G5,R) | CAUGHT (unit: FAIL tests.unit.test_rules.Admissions.test_single_refusals and 3 more) |
| P03 | rules.py | a result may answer a request not addressed to its author | CAUGHT (G6,R) | CAUGHT (unit: FAIL tests.unit.test_rules.Admissions.test_kind_rules_that_pass) |
| P04 | rules.py | a correction may cite another author's record | CAUGHT (G6,R) | CAUGHT (unit: FAIL tests.unit.test_rules.Admissions.test_single_refusals) |
| P05 | rules.py | a ref with the wrong size is admitted | CAUGHT (G4) | CAUGHT (unit: FAIL tests.unit.test_rules.Admissions.test_single_refusals) |
| P06 | rules.py | capacity is 257, not 256 | CAUGHT (G11,R) | CAUGHT (unit: FAIL tests.unit.test_rules.Admissions.test_capacity_boundary and 4 more) |
| P07 | rules.py | a record is received before it was presented | CAUGHT (G7,R) | CAUGHT (unit: FAIL tests.unit.test_rules.Reception.test_refusals_and_order; 1 in ERROR, not counted) |
| P08 | rules.py | signals are not held a minute apart | CAUGHT (G12,R) | CAUGHT (unit: FAIL tests.unit.test_rules.Signals.test_decide_signal and 3 more) |
| P09 | rules.py | a record's state is its most advanced recipient's | CAUGHT (G7,G7b) | CAUGHT (unit: FAIL tests.unit.test_rules.States.test_overall_state_and_answer) |
| P10 | rules.py | a request is answered once any recipient answers | CAUGHT (G6,G7b,R) | CAUGHT (unit: FAIL tests.unit.test_rules.States.test_overall_state_and_answer; 1 in ERROR, not counted) |
| P11 | rules.py | a signal command ending 2 or more counts as queued | CAUGHT (G12) | CAUGHT (unit: FAIL tests.unit.test_rules.Signals.test_text_and_outcomes and 1 more) |
| P12 | rules.py | an artifact one byte over 8 MiB is stored | CAUGHT (G11,R) | CAUGHT (unit: FAIL tests.unit.test_operations.Artifacts.test_refusals and 1 more) |
| P13 | rules.py | causes are checked before recipients | CAUGHT (G5) | CAUGHT (unit: FAIL tests.unit.test_rules.Order.test_refusal_order and 1 more) |
| P14 | rules.py | an enrollment's key is not checked | CAUGHT (G1,R) | CAUGHT (unit: FAIL tests.unit.test_rules.Enrollment.test_check_enrollment) |
| P15 | rules.py | the signal text carries a trailing space | CAUGHT (G12,R) | CAUGHT (unit: FAIL tests.unit.test_rules.Signals.test_text_and_outcomes and 3 more) |
| P16 | record.py | a body of 8,193 bytes is admitted | CAUGHT (G11,R) | CAUGHT (unit: FAIL tests.unit.test_record.Form.test_body_at_its_limits) |
| P17 | record.py | 17 recipients are admitted | CAUGHT (G11,R) | CAUGHT (unit: FAIL tests.unit.test_record.Form.test_recipients_at_their_limits) |
| P18 | canonical.py | canonical objects keep insertion order | CAUGHT (G2,G4,U1,G10,O9,R) | CAUGHT (unit: FAIL tests.unit.test_audit.Plants.test_manual_signal_too_soon_after_automatic_cue and 7 more; 1 in ERROR, not counted) |
| P19 | canonical.py | canonical strings escape every non-ASCII character | CAUGHT (G2) | CAUGHT (unit: FAIL tests.unit.test_canonical.CanonicalForm.test_names_sorted_by_utf16_code_units and 2 more) |
| P20 | journal.py | an event's hash leaves out its time | CAUGHT (G10,R) | CAUGHT (unit: FAIL tests.unit.test_journal.ChainCheck.test_names_the_first_broken_link and 1 more) |
| P21 | journal.py | the audit does not check that an event names its predecessor | CAUGHT (G10) | CAUGHT (unit: FAIL tests.unit.test_audit.Plants.test_payload_and_its_hash_changed_but_not_the_chain and 1 more) |
| P22 | store.py | labels count by two | CAUGHT (G1,G2,G3,G4,G5,G6,G7,G9,G10,O9,R) | CAUGHT (unit: FAIL tests.unit.test_concurrency.Concurrent.test_eight_processes_submit_at_once and 53 more; 2 in ERROR, not counted) |
| P23 | store.py | a first presentation is not journalled | CAUGHT (G1,G6,G7,G9,G10,R) | CAUGHT (unit: FAIL tests.unit.test_audit.Plants.test_admission_rule_broken_in_a_consistent_journal and 36 more; 2 in ERROR, not counted) |
| P24 | store.py | a reception leaves the record presented | CAUGHT (G7,G7b,G9,G10,G11) | CAUGHT (unit: FAIL tests.unit.test_audit.Plants.test_admission_rule_broken_in_a_consistent_journal and 37 more; 1 in ERROR, not counted) |
| P25 | store.py | the worklist gives the newest records first | CAUGHT (G11) | CAUGHT (scenarios: FAIL tests.scenarios.test_artifacts.NamedRefs.test_name_belongs_to_the_reference and 13 more) |
| P26 | store.py | a result never marks its request answered | CAUGHT (G6,G10,R) | CAUGHT (unit: FAIL tests.unit.test_audit.Plants.test_admission_rule_broken_in_a_consistent_journal and 35 more; 1 in ERROR, not counted) |
| P27 | store.py | a signal's outcome is not journalled | CAUGHT (G10,G12,P10,R) | CAUGHT (unit: FAIL tests.unit.test_audit.Plants.test_admission_rule_broken_in_a_consistent_journal and 35 more) |
| P28 | store.py | a commit that timed out on the lock reports committed unknown | CAUGHT (G3) | CAUGHT (unit: FAIL tests.unit.test_journal_boundaries.JournalBoundaries.test_reader_blocks_commit_after_submit_has_written) |
| P29 | commons.py | a worklist never records a first presentation | CAUGHT (G7,G7b,G9,G10,G11,R) | CAUGHT (unit: FAIL tests.unit.test_journal_boundaries.JournalBoundaries.test_worklist_emptied_by_a_competing_reader_appends_nothing and 6 more; 4 in ERROR, not counted) |
| P30 | commons.py | a worklist with nothing new appends an event | CAUGHT (G7) | CAUGHT (unit: FAIL tests.unit.test_journal_boundaries.JournalBoundaries.test_worklist_emptied_by_a_competing_reader_appends_nothing and 1 more) |
| P31 | commons.py | receiving again appends an event | CAUGHT (G7,G9) | CAUGHT (scenarios: FAIL tests.scenarios.test_g07_lifecycle.OneRecipient.test_receiving_again_succeeds_with_duplicate and 2 more) |
| P32 | commons.py | a refused draft is kept | CAUGHT (G4) | CAUGHT (unit: FAIL tests.unit.test_drafts.Drafts.test_resubmit_refuses_ill_formed_drafts_and_removes_them) |
| P33 | audit.py | the audit never finds a derived table different | CAUGHT (G10) | CAUGHT (unit: FAIL tests.unit.test_audit.Plants.test_answer_removed and 12 more) |
| P34 | audit.py | the audit does not re-hash artifact files | CAUGHT (G10) | CAUGHT (unit: FAIL tests.unit.test_audit.Plants.test_artifact_file_damaged and 4 more) |
| P35 | audit.py | the audit does not recompute fingerprints | CAUGHT (G10) | CAUGHT (unit: FAIL tests.unit.test_audit.Plants.test_body_byte) |
| P36 | cli.py | replies lack the final newline | CAUGHT (G13) | CAUGHT (unit: FAIL tests.unit.test_cli.Wrapper.test_version_and_module_entry; 1 in ERROR, not counted) |
| P37 | outcome.py | exit statuses 3 and 4 are swapped | CAUGHT (G3,U1,G10,G12c,F1,G13,R) | CAUGHT (unit: FAIL tests.unit.test_audit.Plants.test_admission_rule_broken_in_a_consistent_journal and 102 more) |
| P38 | store.py | the receive fault point sits before the first row update | missed, explained: AXS_FAULT is a test aid that AXS-1 does not specify; the judge drives only what the specification says | CAUGHT (unit: FAIL tests.unit.test_journal_boundaries.JournalBoundaries.test_receive_fault_follows_exactly_one_uncommitted_row) |

Unexplained misses: 0. Not run: 0.
