# Field exchange

Run from the checkout with Python 3.11 or newer. The tool prints its new run name before setup and writes checkpoints to `.local/sim/<run>/field.jsonl`.

```sh
python -m tools.sim.field.exchange
```

Three generated participant commands run as subprocesses in separate working directories against one fresh SQLite commons. The author also observes. The trace survives the temporary commons, including checkpoints completed before a failed check. Upload `.local/sim/field-*/field.jsonl` as a CI artifact on success and failure. The first line records the checked-out commit and interpreter. Each following line holds the wrapper path, arguments after the wrapper, actual exit status and JSON reply.

The request targets two recipients. Only the first reads, receives and answers. The author's pending list identifies the second. Its premature reception must leave both fields of the journal head unchanged. After the second answers, the receipt identifies each recipient's result, both results cite the request, and the artifact audit agrees with the closing journal head. These are AXS-1 §§4.3, 5, 6.1, 9 and 11 (G6–G8, G10).

Replay exits 0 on success. A violated check exits 1 and writes one line to standard error, `field exchange: FAIL: <reason>`. Missing or malformed evidence exits 2 with `field exchange: incomplete: <what>`. The reader checks the types of the fields the exchange uses. It needs one identity checkpoint per participant followed by 17 command checkpoints. An extra checkpoint or a change in their order fails the check.

## Checking four workers

The worker sessions execute their own commands. The operator keeps the original command observations and selects the checkpoints below into the same JSONL format. The first line gives the installed source commit, interpreter path, Python version and source (“workers” or “stand-ins”) under the keys `commit`, `interpreter`, `python` and `source`. Keep the exact wrapper spelling from each command observation. The checker binds that text to the participant’s initial identity reply. A missing observation leaves the round incomplete.

```sh
python -m tools.sim.field.exchange --prepare
# Place the selected trace in .local/sim/<printed-run-name>/field.jsonl.
python -m tools.sim.field.exchange --check "$run_name" "$author" "$first" "$second" "$observer"
```

Supply the printed run name and four enrolled participant names in duty order. Replay reads the fixed trace in that run. Wrapper addresses in observations serve only as text for identity comparisons. In order, record:

1. Each participant's initial `whoami`, in argument order, before the request.
2. Author submits the request. First recipient lists work, receives the request and submits its result.
3. Observer reads the request receipt. Author reads pending. Observer takes status. Second recipient attempts reception before presentation. Observer takes status again with no intervening state change.
4. Second recipient lists work, receives the request and submits its result.
5. Observer reads the request receipt, reads both results in recipient order, takes status, then audits with artifacts.

Keep the actual arguments. For `receive`, `receipt`, single-record `read` and a result’s `--cause`, either the expected record’s label or its ID works. Options taking values accept both `--option value` and `--option=value`. The worklist uses the default limit of eight, implicit or explicit. The closing audit needs `--artifacts`. No checkpoint overrides wrapper identity.

Submissions must target the assigned peers in any order, with the requested kind, one body source and exactly the request as the cause of each result. This round has no attachments. An explicit `--id` must match the admission. Replay checks the argument structure without opening a body file or reading stdin. Compare the admitted bodies to the assignment separately. A wrong-arguments diagnostic identifies a difference from the trial script. Investigate it before attributing a protocol failure.

Keep extra session activity in the original logs, including retries and failed attempts. Capture each checkpoint when it occurs. Retrospective status cannot recover an intermediate journal head. To exercise the four-participant interface before the live run, generate a trace with `--four-stand-ins` and replay it with the printed run name and `author first second observer`.
