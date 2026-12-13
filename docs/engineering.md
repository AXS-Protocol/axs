# Engineering

This document covers:
- how a change reaches `main`;
- what each check defends;
- how tools are pinned;
- how findings are handled;
- how to run every check yourself.

[`CONTRIBUTING.md`](../CONTRIBUTING.md) says what a change must keep true; this document says how that is checked. The relevant decisions are [0005 on verification](adr/0005-verification-in-layers-each-with-a-planted-defect.md) and [0008 on change sets and real runs](adr/0008-a-change-set-is-proven-in-a-real-run-before-it-reaches-main.md). Record 0008 supersedes [0006](adr/0006-how-a-change-reaches-main.md).

Read the records in `docs/adr/` that touch your change before you change behaviour.

## 1. The line-up

1. **One change, one branch, one pull request** into `main`. A pull request does one thing a reviewer can hold in mind; larger work is a series of pull requests that each pass on their own. Ship the text with the code.
2. **Keep text and behaviour together.** Where the behaviour can be specified up front, start with [`spec/AXS-1.md`](../spec/AXS-1.md) and a scenario. Where the implementation determines the details, document them before the push. A tool (a linter rule, a judge row, a model property, a simulation) states which sentence of the specification or of "What must stay true" it defends.
3. **A decision record when one is needed.** The pull request names the record in `docs/adr/` it rests on, or says that none is needed. A change that makes a new decision of that kind brings its record. A change against an accepted record starts with a new record that supersedes it.
4. **The pull request uses the form** in [`.github/pull_request_template.md`](../.github/pull_request_template.md), as the "Pull requests" section of [`CONTRIBUTING.md`](../CONTRIBUTING.md) describes. It gives:
   - what and why, with the issue it resolves;
   - the kind of change;
   - the sections and guarantees touched;
   - the decision record;
   - compatibility: what changes for an existing user or commons, and how to upgrade;
   - how it is tested, with the planted defect where a check is new;
   - a one-line release note.

   It is written in full, with no hard-wrapped prose and no attribution of any kind.
5. **Check before pushing.** Run the focused checks of section 8 locally; each commit of a series passes them on its own.
6. **Review.** The required hosted checks run on the pull request, and it gets an automated code review and a maintainer's. Every review conversation is resolved before it merges, by a fix or by an answer that gives the reason. Verification reports findings. No separate approval verdict is required.
7. **Merge by rebase** on the hosting service, at the reviewed head and up to date with `main`, then check that `main`'s tree equals the head's. History stays linear; each commit keeps its author, and the hosting service becomes its committer. A macOS failure after the merge goes into a new pull request.
8. **Release.** A release is the pull requests merged since the one before. Before it is tagged, a maintainer installs its wheel in a separate folder with its own commons, records real sessions exchanging work, and compares what they observed with the calls, receipts, journal and audit; blockers are fixed by pull requests first. Its CHANGELOG entry is written from the release notes of its pull requests, and the tag goes on `main`.

## 2. The checks

One workflow, [`.github/workflows/ci.yml`](../.github/workflows/ci.yml), runs on every pull request, on every push to `main`, and by hand.

- Each job reports one check name.
- Each job has a time limit of 15 minutes or less.
- A newer push to a pull request cancels its older run.
- Permissions are none at the top and `contents: read` per job.

### hygiene

Ubuntu, Python 3.14.10, 10 minutes. Every step reports, even when an earlier one failed.

| Step | Defends |
|---|---|
| history (`tools/ci/history.py`) | Every commit in the range has one parent; an author and a committer that are present, well-formed and not an assistant, bot or agent identity (a `noreply` address of one included), with one exception: the committer `GitHub <noreply@github.com>` on a commit reachable from the verified tip of `main` given with `--merged`; no co-author line of any kind, a human's included, and no attribution to an AI, an assistant or a bot in its message; and no machine path in its message or added lines (record 0006). The check finds known automation markers and malformed identities; it cannot establish the person behind a name. |
| gitleaks | No credential in any commit of the range. Pinned binary, default rules. |
| actionlint, zizmor | The workflow is valid, actions are pinned by commit, permissions are least, and no untrusted input reaches a shell. |
| required set (`tools/ci/required_set.py`) | The workflow's check names equal [`.github/required-checks.json`](../.github/required-checks.json) (section 3). |
| `tools/hygiene.py` | No retired words, machine paths or attribution lines in the tree; white space; the packaged vocabulary equals `spec/vocabulary.json`. |
| suppressions (`tools/ci/suppressions.py`) | No inline suppression in `src/` or `tools/` beyond the listed ones still to be removed (section 6). |
| closure (`tools/ci/closure.py`) | "The package has no dependencies": every module `src/axs` imports is `axs` or on a stated list of standard-library modules, and `pyproject.toml` declares no dependencies. It guards against a third-party module arriving by accident or by an ordinary edit. It is not a barrier against code written to evade it; review and the runs of the suites in an environment with no third-party package are for that. The list is the claim: `__future__`, `argparse`, `collections.abc`, `contextlib`, `dataclasses`, `errno`, `fcntl`, `functools`, `hashlib`, `hmac`, `json`, `os`, `pathlib`, `re`, `secrets`, `shlex`, `shutil`, `signal`, `sqlite3`, `stat`, `sys`, `tempfile`, `time`, `typing` and `uuid`, with their submodules; `subprocess` in `axs/signal.py` alone, so outside it the name `subprocess` is a finding in any position, and where the package's signal module is bound by `from axs import signal` or `from . import signal`, or imported from by `from axs.signal import …` or `from .signal import …`, only its listed names are accepted, today `run`: used as `signal.run`, or imported as `from axs.signal import run`; and `importlib` only as `from importlib import resources`. Adding a module is a reviewed one-line change to `STANDARD`, or to `ALSO` for one module, in the tool. Refused, each held by a case in `tests/ci/test_closure.py`: (1) an import statement, `import` or `from … import`, of any module not on the list, and a star import anywhere; (2) a call that names such a module by a literal string through `__import__` or `import_module`, under its own name or any name the module binds to it, by position or by keyword, a relative name resolved against its package; outside `axs/signal.py`, a call that names `axs` or a module in it, a relative name, or a `level` other than a literal 0; a call with a computed name or unpacked arguments; a name bound to an import function and bound any other way in its module; and any other use of an import function, or a string naming one; (3) a name, attribute, imported name or string that reaches the import machinery: `__builtins__`, `__globals__`, `__loader__`, `__spec__`, `__subclasses__`, `modules`, `meta_path`, `path_hooks`, `path_importer_cache`, and the function internals `__closure__`, `__code__`, `__defaults__`, `__kwdefaults__`; (4) one that starts or replaces a program: `system`, `popen`, the `exec` family of `os` with `fexecve`, the `spawn` family, `posix_spawn`, `posix_spawnp`, `startfile`, and the private `_execvpe` and `_spawnvef` (the list was compared with `dir(os)` on Python 3.12 and 3.14); one that loads a SQLite extension: `enable_load_extension`, `load_extension`; or one that starts a debugger or a hook: `breakpoint`, `breakpointhook`; (5) outside `axs/signal.py`: any other use of the signal module bound or imported in those forms (the bare name assigned, passed, returned, stored or given to `getattr`, another attribute, another imported name), `import axs` by an import statement; a package module (bound by `from axs import …` or `from . import …`) imported other than by a top-level statement of the module; a name so bound that is bound in any other way anywhere in the module, in any scope (a parameter, an assignment, a `for`, `with` or `except` target, a comprehension target, a walrus, an import, a function or class name, a pattern capture, `del`, `global` or `nonlocal`); an attribute named `signal` on such a name, or on an attribute chain from one; and any use of such a name other than as the base of an attribute. Every load of such a name then reads the package module, so the rule reads no scopes. It refuses shapes that are not the package's module at run time: the standard `signal` module, or a parameter, bound under the name of a package module the module holds (`from axs import signal` with `import signal` at top level or in a function, or a parameter named `signal`); `axs/signal.py`, the only module that imports the standard module today, is outside this rule; (6) `importlib.resources` beyond its own allow-list: after `from importlib import resources` the only uses accepted are calls of `resources.files` and `resources.as_file` with plain arguments, `files` with an omitted or `None` anchor or a literal one on the list; any other attribute, use or call form of it is a finding. One case imports every standard-library module of the running Python that is not on the list, and each is refused. Known limits, all inside allowed modules: a name computed at run time (`getattr` with a built string, a built key into `builtins` or `sys.modules`); a module off the list reached as an attribute of an allowed module (`tempfile._warnings` is one); the package's signal module re-exported through another package module that binds it (`from axs.commons import signal`, `from .commons import signal`, `vars(commons)["signal"]`), which the check does not follow, though `subprocess` on it stays a finding; a package module's namespace read by a literal key, through `globals()`, `vars()` or `locals()` at module level or through another package module's `__dict__`, which reaches the signal module's other names; `exec` and `eval`, which ruff refuses instead (rules S102 and S307: a case plants both into a copy of a package module and runs `ruff check` on the real configuration, and fails, not skips, where ruff is absent); code compiled from a string and called (`compile` with a function built from the code object); strings evaluated by `typing` (`get_type_hints`, `evaluate_forward_ref`, `ForwardRef`); `axs/signal.py` is the one module trusted with `subprocess`: what its own functions do with it, and what it gives out under its listed names, is held by review and by the tests of the signal command, not by this check. A route through an allowed module is a known limit, named here in the pull request that finds it; a module that is not on the list and is accepted is a defect of the check, fixed with a case. |
| ruff check, ruff format | The style and lint rules of `pyproject.toml`. |
| mypy `--strict` | Types of `src/axs` and of `tools/ci`. |
| tests of the CI tools (`tests/ci`) | Each check above that is ours fails on its planted defect and passes on the tree. |

### tests (system, python)

The unit tests and the scenarios, with `PYTHONPATH=src`, 15 minutes.

- Linux runs Python 3.11, 3.12, 3.13 and 3.14.
- The separate [macOS workflow](../.github/workflows/macos.yml) runs Python 3.11 and 3.14 on pushes to `main` and by manual dispatch. It contributes no required pull request checks. A macOS failure gets a new pull request.

Each cell prints its interpreter and SQLite version first. The scenarios check G1 to G13 through the real command (section 11 of the specification).

A Linux 3.14 cell once ran out of time during scenarios. Within each cell, `tools/ci/scenarios.py` distributes complete discovered modules across four worker processes, largest by test count first. Each scenario still starts the command in fresh processes. Source jobs precompile the package with checked hashes to avoid parsing it anew on every call. The package job uses the installed wheel alone. The runner reports elapsed seconds, test count and skips in the job summary. An empty suite, an incomplete count, a skipped test, a worker crash or any failed test fails the step. The target is about five minutes for scenarios. The job limit stays at 15 minutes.

### package

Ubuntu, Python 3.14, 15 minutes. It checks the distribution as a user receives it:

1. Build the sdist, then build the wheel from the unpacked sdist, so a file missing from the sdist fails here.
2. Check the wheel's files and metadata: the package with `vocabulary.json` and `py.typed`, no tests, no `Requires-Dist`, the console script, and one version everywhere.
3. Install the wheel into a fresh environment and run `axs version` from it.
4. Move `src` away and run the whole scenario suite against the installed package (`AXS_SCENARIOS_INSTALLED=1`).

### Reserved names

Later pieces add `judge`, `sweeps`, `lint`, `model` and `simulation`, each as one job block. A reserved name may be used only once it is also listed as required.

## 3. The required set

Branch protection requires checks by the names the jobs report. [`.github/required-checks.json`](../.github/required-checks.json) lists the six required checks, the two checks that run only on pushes to `main` (`main_push`) and the reserved names. `tools/ci/required_set.py` refuses any of these:

- a required or main-push name that no job reports, a duplicate or a name in both lists;
- a main-push job missing the exact condition `github.event_name == 'push' && github.ref == 'refs/heads/main'`;
- a job whose name is not in the list;
- a reserved name used before it is required;
- a trigger outside the accepted shape: any key under `on.pull_request`, any key under `on.push` but `branches`, and an `on.push.branches` that lacks `main` or holds anything but plain branch names (a letter or digit, then letters, digits, `.`, `_`, `/` or `-`), so a pattern or a `!` negation is refused;
- a listed name reported by any other workflow file beside `ci.yml`, counting a matrix job whose name has no expression as `NAME (…)`, since GitHub appends the matrix values to it;
- a matrix job in `ci.yml` whose name does not use the matrix;
- a job-level `if:` on a required job;
- a required job that needs a job which is not required.

A renamed job or a changed matrix value therefore fails `hygiene`, instead of leaving a required check that never reports.

What the check holds is a stated list: the shape of the two triggers (`pull_request` with no keys; `push` with only `branches`, a list of plain branch names that includes `main`) and the shape of the required jobs as listed above. A shape outside the list is refused, not interpreted: `m*` is a finding although GitHub would match `main` with it. A later point raised against the check is therefore either such a false refusal, which is harmless and costs only a plainer workflow, or a real hole in a stated list, which is fixed in that list.

A file whose shape the check cannot read is unreadable input, and the check exits 2 and says which value, since it cannot say which names that file reports. For every workflow in the folder, `ci.yml` and any other alike, that is: not valid YAML; not a mapping; `jobs` present but not a mapping (an empty list, `false` or null included; only an absent `jobs` reads as none); a job id that is not a string; a job that is not a mapping; a job's `name` that is not a string, `strategy` that is not a mapping, or `needs` that is neither a string nor a list of strings. For `ci.yml` also `on.pull_request` or `on.push` that is neither null nor a mapping, and `on.push.branches` that is not a list of strings. For `required-checks.json`: not valid JSON, not a mapping, or `required`, `main_push` or `reserved` present but not a list of strings. A `matrix` that is not a mapping (an expression or null), an axis that is not a list, and an `include` that is not a list (an expression, `false` or null) are findings instead (exit 1): GitHub accepts an expression there, and the check cannot compute it. In both tools a default applies only when a key is absent; a present value is checked for its shape first. `closure.py` likewise exits 2 when `pyproject.toml`'s `[project]` is not a table, its `dependencies` not a list or its `optional-dependencies` not a table.

GitHub counts a skipped required check as passed. The last two refusals above limit skips by construction. A required check is skipped only when a required check it needs has failed. Here `tests` and `package` need `hygiene`, so a run whose hygiene fails spends no further minutes, and the failed `hygiene` blocks the merge. A skipped matrix job reports one check under its unexpanded name (`tests (${{ matrix.system }}, ${{ matrix.python }})`), so the four required `tests (…)` checks stay waiting. That also holds the merge.

A change to the list changes branch protection too. Only the owner changes repository settings, so such a pull request says so, and the setting changes with the merge.

## 4. The matrix and the minutes

The repository is private, and a macOS minute is billed as ten Linux minutes. Durations measured when the matrix was Linux and macOS on all four versions:

- a Linux cell took about 10 minutes;
- a macOS cell took about 7.5.

Using those historical timings, a pull request or manual run costs about 53 Linux minutes. The estimate for a push to `main` includes both macOS cells.

| Job | Cost (Linux minutes) |
|---|---|
| hygiene | 2 |
| 4 Linux test cells | 40 |
| 2 macOS test cells | 160 (16 macOS minutes) |
| package (estimated) | 11 |
| **Total on a push to main** | **≈ 213** |

The eight-cell matrix cost about 360. macOS keeps the oldest and newest Python. The reason to test it at all is the platform's file and lock behaviour, and Linux covers the minor versions in between.

What the platform must offer is stated in code: `platform_supported` in `src/axs/enrollment.py` requires ten members of `os`, the four flags `O_NOFOLLOW`, `O_DIRECTORY`, `O_CLOEXEC` and `O_NONBLOCK`, and six operations that must accept a folder descriptor (members of `os.supports_dir_fd`): `os.open`, `os.stat`, `os.rename`, `os.unlink`, `os.mkdir` and `os.link`. Where one is missing, every command ends after its arguments are read with failure `unsupported_platform`, as it does where the linked SQLite has no STRICT tables.

## 5. How a tool is pinned

- **Actions:** by full commit SHA, with the version in a comment.
- **Binaries** (actionlint, gitleaks, ruff, zig):
  - [`tools/ci/binaries.json`](../tools/ci/binaries.json) gives the URL and SHA-256 per platform;
  - [`tools/ci/bootstrap.py`](../tools/ci/bootstrap.py) fetches over HTTPS only, refuses a checksum mismatch or an unsafe archive, and puts the tool on `PATH`.
- **Python tools:** `tools/ci/locks/<name>.txt` holds every package with its hashes, installed with `--require-hashes --only-binary=:all: --no-deps`; `<name>.in` is the source of each lock.
- **Build backend:** `tools/ci/locks/build.txt` pins the setuptools wheel by version and SHA-256. Verify the wheel digest against PyPI when updating the lock.
- **Updates:** Dependabot proposes updates to actions and locks weekly, after a cooldown of seven days. Its pull request is a notice, not a change to merge: the history gate admits no bot identity, so its `hygiene` fails. A maintainer re-commits the update under their own identity on a branch of their own, where it gets the full run, and closes the bot's pull request.

Nothing in `src/axs` depends on any of these tools.

### Release

The [release workflow](../.github/workflows/release.yml) runs only when a maintainer starts it by hand in the upstream repository; nothing starts it on its own. It runs on a tag, which must be `v` followed by the exact package version. The build job reads the repository only, uses the same backend and checks as the package job, then runs `twine check --strict` on the sdist and wheel. The release lock covers this metadata check only. To refresh it, review the check command's imports, update `tools/ci/locks/release.in` and regenerate with `uv pip compile --no-deps --generate-hashes --no-header --no-annotate tools/ci/locks/release.in -o tools/ci/locks/release.txt`. Verify both distributions in an isolated environment before committing.

Publishing to PyPI needs a GitHub environment named `pypi` that has a maintainer as its required reviewer, and this repository, workflow and environment registered as a [trusted publisher](https://docs.pypi.org/trusted-publishers/) at PyPI. Set up the environment and its reviewer before registering the publisher: GitHub creates an environment that a job names but that does not exist yet, without any protection. Only the publish job runs in that environment and can request an identity token. It checks out nothing and uploads the files the build job made. Until the trusted publisher is registered, the workflow can build and check but cannot publish. The workflow attaches no files to a GitHub release and changes no release.

## 6. Findings are fixed, not silenced

A finding of a linter, type checker or scanner is fixed in the code.

**Rules off in `pyproject.toml`.** Where a rule cannot apply at all, it is turned off there for the narrowest set of files, with its reason on the same line. These are off today:

- PLR2004 and S101 for the repository;
- S and PLR0913 for `tests/*`;
- S603 (running a process) for `src/axs/signal.py`, which runs the operator's signal command;
- S603 for `tools/ci/*`, which run git and the built command.
- S603 for `judge.py`, `plants.py`, `sweeps.py` and `test_evidence.py` under `tools/verify/`. They start the command and test suites with explicit argument lists.

**Inline suppressions.** The package and the tools carry none: no `noqa`, `type: ignore`, `pragma: no cover`, `nosec`, `pylint: disable` or `fmt: off`. A test may carry one only where breaking the rule is the purpose of the test, with the rule and the reason on the line.

`tools/ci/suppressions.py` refuses any new one in `src/` or `tools/`. It also refuses a listed one that is gone, so the list only shrinks.

**Still to remove.** The 5 suppressions that remain are all `noqa: S608` on SQL built from constant column lists. The linter's literal-SQL rule (piece 3) turns them into plain literals:

| File | Lines |
|---|---|
| `src/axs/store.py` | 155, 156, 158, 162, 166 |

## 7. Planted defects

A new check counts only when it has been seen to fail (record 0005).

1. Run the check on a baseline without the plant; it must pass.
2. Plant one defect it should catch.
3. Run it again: a named test or job must FAIL. An ERROR, a crash or a skip is not a catch.

`tests/ci` plants each of these against the check that must catch it:

- **history:** an assistant, bot or agent identity as author or committer, a missing name, a control character or another malformed identity, a co-author trailer (a human's included), an attribution trailer, a machine path (including the macOS temporary folders), a merge commit, and an empty range, which must end at exit 2; its passing baselines are a human author with a GitHub privacy address and a different human committer, and a human author with the committer `GitHub <noreply@github.com>` on a commit reachable from the tip given with `--merged`, which is a finding on any other commit;
- **closure:** a third-party import, static or dynamic; every standard-library module not on the list, in one case; each route found in review; an import function used other than by a direct call or named in a string; a dynamic import of `axs`, of a module in it, of a relative name or at a level other than 0; a name of an import function bound any other way anywhere in the module (every binding form, at module level and in function and class bodies); each name that reaches the import machinery, loads a SQLite extension or starts a debugger; each of the 24 names that start or replace a program, the test's list compared with the tool's so that a name dropped from either fails; a star import; `subprocess` outside `axs/signal.py` in each position; each other use of the package's signal module outside it; a package module imported other than at the top level, five class-body forms among them; each other binding of its name in any scope, the standard module in a function and a parameter of that name among them; each use of a package module other than as the base of an attribute; with the listed forms and four shapes that are not the package's module (the standard module bound in a function of a module that holds no package module of that name, the standard module passed as a parameter, a class attribute, an object's field) as passing baselines; each use of `importlib.resources` outside its allow-list; a misshapen `pyproject.toml` (exit 2); a declared dependency; and a planted `exec` and `eval` that ruff must report on the real configuration;
- **required set:**
  - a renamed job;
  - a changed matrix value;
  - a job-level `if:` on a required job, a missing macOS cell, a weaker macOS condition or a required job waiting for macOS.
  - a required job that needs a missing job;
  - each trigger key outside the accepted shape under each trigger (a path, branch, event-type or tag filter, `branches-ignore`, and an invented key that no list names), and a push branch that is a pattern or a `!` negation, or a branch list without `main`;
  - a required name reported by another workflow, also by a matrix job GitHub names by appending its values;
  - another workflow that is not valid YAML, and each misshapen value listed in section 3, in another workflow, in `ci.yml` and in `required-checks.json` (exit 2), and a matrix or include of another shape and an empty `needs` (exit 1);
- **suppressions:** an inline suppression;
- **wheel check:** a wheel that declares a dependency or lacks its vocabulary.

A plant that the check misses is a defect of the check, not of the plant.

## 8. Running the checks yourself

From the repository root, with Python 3.11 or later. Each tool in `tools/ci` prints one line per finding and exits 0 when clean, 1 with findings, and 2 when it cannot read its input; `bootstrap.py` exits 3 when a tool cannot be installed, which includes a download cut short and a Python older than 3.11.4, whose `tarfile` lacks the extraction filters it relies on. `history.py` takes `--range BASE..HEAD` or `--commit SHA`. It names no person: it accepts any well-formed author and committer that is not an assistant, bot or agent identity, and its tests use synthetic identities.

Install the tools first, in a virtual environment made with Python 3.11.4 or later. `python -m pip install --require-hashes --only-binary=:all: --no-deps -r tools/ci/locks/hygiene.txt -r tools/ci/locks/mypy.txt` installs PyYAML and `mypy` from their hash locks, and `python tools/ci/bootstrap.py ruff` installs `ruff` and writes its path to `.cache/ci/installed.json`: put the directory that contains it on `PATH`.

```sh
PYTHONPATH=src python -m unittest discover -s tests/unit -t .
python -B -m compileall -q -f --invalidation-mode checked-hash src/axs
python -I -B tools/ci/scenarios.py
python -I -B tools/hygiene.py
python -I -B tools/ci/suppressions.py
python -I -B tools/ci/closure.py
python -I -B tools/ci/history.py --range origin/main..HEAD
python -I -B tools/ci/required_set.py            # needs PyYAML
python -I -B -m unittest discover -s tests/ci -t .  # the required-set tests need PyYAML
ruff check . && ruff format --check . && mypy --strict src/axs && mypy --strict tools/ci
```

The package check, in a throwaway virtual environment:

```sh
python -m pip install --require-hashes --only-binary=:all: --no-deps -r tools/ci/locks/build.txt
python -B tools/ci/package_check.py build /tmp/axs-dist
python -B tools/ci/package_check.py check /tmp/axs-dist
```

Then install the wheel into a second environment and run `python -B tools/ci/package_check.py smoke AXS`, where `AXS` is the path of the `axs` command installed there, then the scenarios, from a copy of the checkout with `src` moved away and `AXS_SCENARIOS_INSTALLED=1` set.

actionlint, zizmor and gitleaks run on the hosted runner. `python tools/ci/bootstrap.py actionlint gitleaks ruff` installs the pinned binaries into `.cache/ci` if you want them locally.
