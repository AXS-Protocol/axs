# Scripted histories

The runner starts real AXS command processes against one fresh SQLite commons. Participants are synthetic names, not native agent sessions. No model or runtime adapter is called. It imports no admission rules, store helpers or independent oracle.

Run from the repository root, with Python 3.11 or later and no installed dependencies:

```sh
python -B -m unittest discover -s tools/sim -p 'test_*.py' -v
python -B -m tools.sim.run
```

The tool creates and prints a fresh run name under the clone’s `.local/sim/`, found from its own file location. That folder contains one JSON Lines history per seed and `summary.json`. No simulation command accepts a filesystem path. Existing run and history names match `[A-Za-z0-9][A-Za-z0-9._-]{0,63}` and are resolved by `paths.named`; separators, dot paths and symbolic links are refused. The root cannot be a symbolic link. The source under test is always the clone’s own `src/axs`. The default schedule uses seeds 1, 7 and 42, three participants and 80 commands per seed, within one shared 270-second budget. Ordinary child commands have a 15-second deadline and a 1 MiB cap per output stream. Each history has a 32 MiB output cap. Children receive a disposable HOME and configuration folder. Every child is in its own process group, which is stopped and drained when the deadline or output limit is reached. The fresh commons and home live in a temporary state folder inside the run folder and are removed after the history; the evidence is retained. The concurrent launcher takes only a run name and request name, then validates the request’s generated names and operation before creating its ready file.

For a longer, explicitly requested run:

```sh
python -B -m tools.sim.run --participants 16 --commands 500 --seeds 11 12 --seconds 900
```

At most 16 participants, 1,000 commands per seed, 32 distinct signed 64-bit seeds and 1,800 seconds total are accepted. The setup itself must fit the command budget. These are runner budgets, not claims of protocol capacity, throughput or native scale.

## What is chosen

A fixed prefix makes each seed exercise all six record kinds, registered artifact transfer, presentation, single and batched reception, repeated reception, reception before presentation, both commit-side crash points, identical-ID resubmission, two simultaneous submitters, a recorded signal and a rate-limited signal, stdin bodies, the original 8,192 and 8,193-byte samples and over-limit lists. The G11 judge exercises the current 65,536-byte boundary. When the budget allows a further command, the sender asks for the opening request's receipt. The remaining commands are chosen with weights, with an explicit refusal choice every fifth position. Some other choices can also be refused. The observed refusal fraction comes from the recorded replies.

Choices are indexed by a SHA-256 stream of `seed:counter`. This is solely reproducible scheduling, not a source of enrollment credentials. Every submitted record has an explicit deterministic UUID. The seed fixes command inputs and order of launch; it does not fix wall times, enrollment randomness or the order in which concurrent transactions acquire SQLite's lock.

The two concurrent processes first wait on a common barrier. Once both report ready, the barrier opens. Their entries share a `batch` value and the same before/after journal heads. Those heads bracket the entire group. They cannot establish which member changed the journal.

The runner waits up to the command budget (15 seconds by default), bounded by the remaining history budget. Each launcher allows one extra second after readiness (16 seconds by default). If release stalls, a launcher that gives up before entering AXS writes a timeout marker and exits 75 with a dedicated diagnostic. The runner requires that status, empty stdout and either the marker or the diagnostic. This records `launch_error` even when the parent timed out before reading stderr. A parent timeout alone remains `timeout`. Either censors the history.

The generator does not model expected record state. It keeps identifiers it generated so later commands can cite them, including identifiers from failed submissions. It intentionally exercises refusal paths. A schema/table is never seeded or repaired by the runner.

## Checks and limits

| Runner check | Specification boundary |
|---|---|
| One UTF-8 JSON object without duplicate members, exactly one trailing newline and an exit matching the reply class | Appendix A, §10 and G13 |
| A serial refused command preserves journal position and hash | G8 |
| A serial read, empty worklist, duplicate submission or artifact put, or wholly duplicate receive preserves journal position and hash | §9, G9 |
| Final `audit --artifacts` completes and reports pass | §9, G10 |
| Complete observations, stable source hashes, no exhausted budget | Instrument validity |

The runner checks the reported ending against the exit status and the codes in its own checkout’s `spec/vocabulary.json`. At exit 0, `watch` needs a positive integer `new` and `await` needs boolean `satisfied` set to true. At exit 1 those values must be zero and false respectively.

A failure needs diagnostic text. Exit 3 requires `committed: no`. Exit 4 requires `committed: unknown` and a recovery instruction in `next`. Section 10 rules out unknown for `commons_unavailable`, `draft_error`, `unsupported_platform` and `audit_failed`. A schedule alone cannot establish whether a commit was requested. The independent judge checks whether the observed failure was justified.

The runner checks explicit duplicate flags in successful replies. A serial worklist must also preserve the head if every returned record ID appeared in an earlier successful worklist for the same participant. The runner makes no inference from timestamps or unseen IDs. The independent judge checks whether the flags are truthful and evaluates unmatched presentations.

The simulation tests run five clean CLI histories and five disposable copies with an extra journal event on a duplicate artifact put, submit, resubmit after a committed crash, repeated worklist or second receive. In each pair the last command succeeds and both audits pass. Only the altered copy must fail the journal comparison at the last step.

A planned `AXS_FAULT` crash must exit 137 with no stdout at its named point; it is recorded separately as `injected_crash`. It is not an ordinary command satisfying G13. A fault that is not reached fails the instrument check. Timeouts, output caps and missing observations censor the history and make the run unsuccessful. An unexpected malformed reply or exit is a named failure.

The independent judge drives AXS directly. It does not read this history format. A runner pass alone does not establish exact routing, answer semantics or every guarantee. Mixed concurrent groups do not claim per-command G8/G9. A process kill does not prove durability against power loss. Signals only reach a recording script. The runner does not qualify the signal timeout or every protocol capacity boundary; the existing scenarios cover those separately. With 16 enrolled participants, a valid record can name at most 15 other participants; this does not exercise an accepted 16-recipient record.

## History interface: `axs-history-1`

Each finished row is flushed immediately. A truncated file or a file without its footer is incomplete and cannot pass. All text is generated test data; no enrollment contents are included. Temporary paths can occur in bindings and replies. Histories belong in CI artifacts, not git.

- `type: header`: `format`, integer `seed`, optional `generator`, ordered `participants`, `source` (`head`, `dirty`, package and runner hashes), `limits`, and `inputs` describing the artifact filename, bytes, size and digest.
- `type: observation`: an observer `status` command, labelled `role: before|after`, group-start `index`, capture and parsed `reply`. Observers are separate from workload commands.
- `type: step`: `index`, `batch` (integer or null), optional `batch_size`, `participant` (name or null for operator), logical `command`, concrete `argv`, `bindings`, exact `stdin`, `exit_status`, bounded `stdout`/`stderr`, parsed `reply` or null, `journal_before`/`journal_after`, `fault`, `injected_crash`, `observation`, `elapsed_ms`, wall-clock `started_ms`/`ended_ms`, and `signal_capture`.
- `type: footer`: `result: pass|fail|censored`, `censored`, named `failures`, `completed_commands`, and the final `audit` capture/reply.

`argv` contains AXS tokens, not the interpreter invocation. Option values are retained verbatim except the commons and interpreter paths, represented as `${COMMONS}` and `${PYTHON}`. `bindings` supplies their concrete values. The logical signal-command token is `${SIGNAL_COMMAND}`; `argv` contains its actual JSON argument list with the two path substitutions. `fault` is null or `{ "kind": "die_before_commit", "env": "AXS_FAULT=die_before_commit" }` (or `die_after_commit`). `signal_capture` is the recording command's newly written lines, or null for a target without that command. Source identities are measured again at the end. The header also identifies the runner source files separately, including when the candidate is a planted copy.

Replay keeps enrollment and signal configuration outside concurrent groups. Each signal command gets its own named pipe under its run directory. The runner keeps the only reader, captures the lines verbatim for the judge to compare with the nonce, then closes and removes the pipe even when a command times out. The fixed recorder uses a nonblocking write, cannot create a missing pipe and sets a five-second alarm on startup. Closing the reader prevents a late write from reaching the history. It does not prove that the detached recorder process has ended.

The generator marks its own histories with `"generator": "tools.sim.schedule.generate"`. The reader regenerates the schedule from the seed, participant count and `limits.max_commands`. Each retained operation, its grouping and any declared group width must match. Unknown generators are refused. Unmarked histories, including older generated captures, follow the custom schedule rules even when the seed and all retained commands match a generated run.

The writer copies the planned number of commands released together into `batch_size` on every grouped step. Serial steps omit it. Each group must either omit the member throughout or declare the same integer from 2 to 16 throughout. A complete group must contain that number of rows. For example, ten retained rows declaring sixteen commands can occur only at the end of an incomplete capture. Prefix replay excludes all ten. Sixteen retained rows of sixteen can be replayed together, but cannot certify a missing suffix. Without a marker or a declared width, prefix replay conservatively excludes the final group of an incomplete capture.

Before releasing a group the runner checks every ready marker, the time remaining and whether any child task has already ended. A child can still exit between that check and release. Concurrent steps are emitted in launch order after the shared final head is observed. Their individual timestamps are captured independently. An interruption during a group can leave only its earlier observations. The absent footer prevents that prefix from passing.

The footer counts retained steps only. Missing evidence for a required journal comparison censors the history. The closing Git calls share the remaining time. A failed source check or one finishing late, even with matching hashes, also censors the history.

### What replay checks before it starts

The reader checks the retained commands before selecting a prefix. It uses the current checkout and fresh bindings. It never opens a path from a capture. A command-only schedule can omit execution metadata. A minimal fixture can omit counts. Neither can serve as a green control baseline.

| History member | Check or limit of the evidence |
| --- | --- |
| Header `type`, `format` | First row, `header` if specified, format `axs-history-1`. Later rows are observations, steps or one final footer. Duplicate JSON members and nonfinite numbers are refused. |
| `seed`, `participants`, `generator` | Signed 64-bit integer and 3–16 consecutive names beginning with `peer-0`. The sole supported marker requires generation from those inputs and the plan. Unmarked choices have no independent schedule. |
| `source.head`, `source.dirty`, `source.sha256`, `runner_sha256` | Git object ID shape, boolean and nonempty SHA-256 inventories. Compare the runner files when the source includes them. A disposable package may have no runner files. Only the planting control compares the complete package inventory with the current checkout. The old Git state cannot be recovered from these claims. |
| `inputs[].filename`, `generator`, `text`, `size`, `sha256` | Compare the full description with the literal artifact that replay will write. |
| `limits.max_commands` | Integer from the retained count through 1,000. Required for marked histories. A pass must reach the plan. Failure and censorship can end earlier. |
| `limits.history_seconds`, `command_seconds`, `output_bytes` | Finite nonnegative remaining time, positive command time and positive integer stream cap. Completed streams must fit the recorded cap. Historical deadlines cannot be reconstructed. Current budgets apply to replay. |
| Step `type`, `index`, `participant`, `command`, `stdin` | Consecutive zero-based step indexes. Known command, participant from the list or null, string arguments without NUL, bounded UTF-8 stdin, canonical submit ID and restricted options. Invalid protocol inputs can be deliberate. All marked operations must match regeneration. |
| `batch`, `batch_size` | Contiguous groups, nonnegative integer identity, bounded width and agreement among declarations, retained rows and any regenerated width. An unknown or short final group is omitted from an incomplete prefix. |
| `fault.kind`, `fault.env`, `injected_crash` | Only the two named submit or resubmit faults with matching environment. A passing capture requires the corresponding empty stdout, crash observation and exit 137. |
| `argv`, `bindings.COMMONS`, `bindings.PYTHON` | Compare recorded arguments with the normalized logical command and consistent absolute bindings. Older captures may append enrollment after `--`. Fresh execution places it before `--`, so a previous usage error may now reach the command. |
| Observation `type`, `role`, `index`, step `journal_before`, `journal_after` | Check role and index range. A fresh commons has no journal before `init`. Its first successful initialization has only an after observation. A usage error before the store exists can have neither head. Once the journal exists, a recorded pass requires observations before and after each group. Compare positions and hashes and repeat serial stability checks. Other results may lack these links. A group cannot establish individual write order. |
| Capture `observation`, `exit_status`, `stdout`, `reply`, `stderr` | Check parsed output against the recorded reply. Passing records also require complete observations and the expected exit class or planned crash. A failing command may have malformed output. Diagnostics cannot be independently reconstructed. |
| `elapsed_ms`, `started_ms`, `ended_ms`, `signal_capture` | Time samples, if present, must be nonnegative integers on every step, observation and audit, including crashes and censored runs. Wall time can jump independently of elapsed time. Recorded steps allow a string list only for signal, or null. Recorder lines cannot establish runtime delivery. |
| Footer `result`, `censored`, `completed_commands` | Pass, fail or censored with the matching boolean. The integer count, if present, equals the retained step count in both modes and for all results. As in the writer, timeout, output limit or launch error on a step requires censorship, as does an incomplete observer or final audit. |
| `failures[].step`, `check`, `detail` | Nonempty check name, step in range through the closing boundary, optional text detail. A pass has no failures. A reported incomplete run cannot be an ordinary failure. Historical failure details are diagnostic and are not instructions. |
| `audit` and its capture fields | Check the raw reply, status and final audit failure marker. A recorded pass must close at the observed journal position and hash. Only a fresh run can audit its new database. |

The reader cannot authenticate a coherently rewritten capture. For an unmarked history the footer’s result, completed command count and failure list are trusted inputs once they agree with the retained evidence. A cut at a group boundary with a matching shorter plan, audit and footer can replay as complete. Custom commands, historical identities, runtime settings, clocks, diagnostics and recorder output also depend on the source.

A generator marker checks the retained operations against the stated plan. It catches a pass cut short with the original plan intact. A marked failure can legitimately end early, so a matching invented failure can also pass this check. A rewritten plan that generates the same retained operations cannot be distinguished from a genuine shorter plan.

## Replay and inexpensive shrinking

Only explicit `--prefix` can discard an unfinished final object without a newline. The reader checks that the fragment can end as a valid object, reports `torn_final_row` and never runs the fragment. A complete final object needs no newline. Interior damage, duplicate members, nonfinite numbers (including overflow such as `1e309`) and fragments after a footer are errors. The same numeric limit applies to live CLI replies.

Replay is exact by default. A censored capture or one missing its footer stops before launching a command, with one diagnostic and status 2. This also applies to a capture ending in a serial step. The library functions `load` and `schedule_from_rows` enforce the same rule. An authored schedule with just the format, seed, participants and logical command steps has no execution evidence and can still run as written.

Use `--prefix` to investigate retained commands. If the final group of an incomplete capture has no evidence of its original width, the tool omits that entire group. If nothing remains it refuses. Each output line and `summary.json` carry `replay_prefix` with the source condition, retained and selected command counts, plus the omitted batch and retained members when applicable. The command returns 1 even when `prefix_result` is `checks_satisfied`. The audit describes only the fresh execution. The original capture stays intact.

```sh
python -B -m tools.sim.run --replay history-EXAMPLE --history seed-1.jsonl
python -B -m tools.sim.run --replay history-EXAMPLE --history seed-1.jsonl --prefix
python -B -m tools.sim.run --seeds 1 --shrink
```

Replace `history-EXAMPLE` with the printed run name. Replay creates a new run folder. It takes the saved operation schedule, stdin, IDs and fault points, and creates fresh state. Before launching anything it checks participant identities, explicit submission IDs, fault names, consecutive steps and contiguous concurrency groups of two to sixteen commands. Enrollment paths cannot be supplied by a replay, commons paths must resolve to its fresh directory, and signal programs must be the recording command. It ignores saved interpreter and source paths and always executes the clone’s own package. The only alternative source is a control copy created by the tool within its own run folder. Reproducing a concurrency failure can depend on scheduling, so an unsuccessful replay remains recorded.

Replay and the refusal control read regular files up to 33 MiB. The reader opens the final name without following links or waiting for a pipe writer. It checks type and size on the same descriptor it reads. This does not prevent replacement of a parent directory. The limit allows for the footer after the 32 MiB history budget. At most 3,002 rows fit the schedule of 1,000 steps, two observations per step, a header and a footer. The control checks the baseline and extracts its schedule from the same bounded read. Its 120-second budget starts before that read.

The shared resolver raises `ValueError` for an unusable name, root or run directory. An invalid command-line lookup gives a usage error. A collision during execution censors the invocation with status 2. A run never reuses an existing directory.

If signal registration precedes `init`, the runner records the CLI's `commons_unavailable` failure. Registration needs no file in the commons.

The runner stops on the first failed check and saves the failing seed. With `--shrink`, when at least 20 seconds remain, it reruns the executed prefix. It reports `reproduced: true` only when a completed rerun fails the same checks at the same steps. A censored rerun cannot confirm a failure, even when the failure lists match. Both captures remain. Finding a globally minimal history is outside the pull-request budget.

## Delivery

The intended required check is `simulation`, shared with the field exchange. The workflow uploads `.local/sim/` as its artifact on pass and failure. Workflow integration follows the CI foundation's merge and the named integration call. A larger manual run is separate from the required fixed seeds. Hosted acceptance requires the exact-head job, a real planted refusal-write defect detected and replayed within the budget, and an independent READY. Local checks alone do not grant that acceptance.

The real control is repeatable from a green seed-1 history of the same package:

```sh
python -B -m tools.sim.controls --baseline history-EXAMPLE --history seed-1.jsonl
```

It requires a complete, uncensored green baseline covering the same three-participant schedule. Source identity includes runtime resources such as `vocabulary.json`. It checks the complete source inventory without opening any manifest-supplied path, then copies `src` into disposable storage under its newly created control-run folder, plants one event append in refusal accounting, requires the named G8 failure, and replays the retained prefix. Both audits must still pass: this control specifically measures journal-boundary detection. It never edits the working package. Its own deadline is 120 seconds, separate from the baseline; the hosted step must account for both budgets.

Before planting, the control requires the complete recorded evidence and the current package inventory. The table above lists the checks it shares with replay.
