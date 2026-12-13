# Contributing

AXS is kept small on purpose. A change is welcome when it makes the protocol more reliable or easier to use correctly, and it is judged against the list of what AXS leaves out (the specification, section 13, and the [plan](docs/roadmap.md)).

## The order of a change

1. **The specification first.** Behaviour is defined in [`spec/AXS-1.md`](spec/AXS-1.md) and the closed sets in [`spec/vocabulary.json`](spec/vocabulary.json). A change to the protocol starts there, in plain words, with the guarantee it touches and how that guarantee is checked. Work that implements what the specification already says needs no change to it: the section it implements is the starting point.
2. **Then a scenario.** The suite in `tests/scenarios/` drives the real command from outside and is written from the specification, not from the code. Add or change the scenario that would fail without your change.
3. **Then the code**, with its unit tests. [`docs/design.md`](docs/design.md) explains the structure and, in its last section, what each kind of change must bring with it.

## What must stay true

- Nothing the rules that decide (`rules`, `record`, `canonical`) import, directly or through another `axs` module, reads or writes, except `axs.vocabulary`, which reads the packaged vocabulary once when it is imported.
- The audit imports only the standard library, `canonical`, `journal` and `vocabulary`.
- Every refusal has a code in the vocabulary and leaves the journal unchanged.
- Every change of state is one journal event, committed in the same transaction.
- Apart from its enrollment, no command takes a path from a participant.
- The package has no dependencies.

## Before you send a change

Use the tool versions CI uses. CI runs these checks on Python 3.14.10. Work in a virtual environment made with Python 3.11.4 or later (`python3 -m venv .venv`, then `. .venv/bin/activate`), so that `python` below is its interpreter. The first command installs `mypy` from its hash lock. The second installs `ruff` on Linux x86-64 or macOS arm64 and checks its SHA-256; it needs Python 3.11.4 or later, for `tarfile`'s extraction filters. It writes the path of the `ruff` executable to `.cache/ci/installed.json`: put the directory that contains it on `PATH`.

```sh
python -m pip install --require-hashes --only-binary=:all: --no-deps -r tools/ci/locks/mypy.txt
python tools/ci/bootstrap.py ruff
```

Then:

```sh
PYTHONPATH=src python -m unittest discover -s tests/unit -t .
python -I -B tools/ci/scenarios.py
python tools/hygiene.py
ruff check . && ruff format --check . && mypy --strict src/axs
```

All of them pass on the main branch, and a change keeps them passing. A linter or type finding is fixed in the code, not silenced.

[`docs/engineering.md`](docs/engineering.md) gives the whole line-up: how a pull request reaches `main`, each CI check and what it defends, how tools are pinned, the planted-defect rule, and how to run every check yourself. An agent session working here starts with [`AGENTS.md`](AGENTS.md). The decisions that shape AXS are recorded in [the ADRs](docs/adr/). Read the relevant ones before changing behaviour.

Follow the [code of conduct](CODE_OF_CONDUCT.md). For a security problem use the [private reporting instructions](SECURITY.md).

## Pull requests

- **One change per pull request.** A pull request does one thing a reviewer can hold in mind: a feature, a fix, a documentation change or a tooling change. Split larger work into a series that each pass on their own.
- **Branch names** say what the branch does: `feature/…`, `fix/…`, `docs/…` or `ci/…`. A pull request's title says what it changes; releases are not pull requests.
- **Commits** are small and focused. The message reads `area: what and why`, for example `store: refuse an undecodable recipient as a domain refusal`, with a body that explains why when the subject cannot. Commits carry no trailers: no co-author, sign-off or generated-by lines. The history check refuses them, and it refuses assistant, bot and agent identities as author or committer.
- **The description** follows the [template](.github/pull_request_template.md): what and why, the specification sections it follows or changes, compatibility, how it was tested and a one-line release note.
- **Every pull request is checked**: the required CI jobs (hygiene, package, and the tests on Linux with Python 3.11 to 3.14) run on it, and it gets an automated code review. A maintainer reviews it too. Every review conversation is resolved before it merges, by a fix or by an answer that gives the reason.
- **`main` takes only pull requests.** Nobody pushes to `main` directly and it cannot be force-pushed. A pull request is merged with GitHub's rebase merge, so the history stays linear; keep your branch up to date with `main` by rebasing, not merging.
- **Releases are separate from pull requests.** When the changes for a version are on `main`, a maintainer tags that commit and publishes the release; its CHANGELOG entry is written from the release notes of the pull requests it contains.
- **Security problems** never go in a pull request or issue: follow [SECURITY.md](SECURITY.md).

## Reporting a problem

Say what you ran, what you expected from the specification (name the section), and what the command printed, with its exit status. Share a minimal example with invented participants. Remove keys, private paths, session markers and record bodies. Never attach a commons folder.
