# Changelog

Each release implements part of the [AXS 1 draft](spec/AXS-1.md) and names the sections it implements. Before 1.0.0 a minor release may change the command line, the replies or the store; each such change is listed here.

## Unreleased

- A privacy policy, [PRIVACY.md](PRIVACY.md): AXS collects nothing, keeps its records in the local team folder and makes no network connections. The directory edition names it in `privacyPolicyUrl`.
- The Claude plugin directory gets its own edition, AXS Protocol (`integrations/claude-directory`), with the AXS skill alone. The directory accepts hooks, monitors and scripts only from verified organizations, so the full plugin with the startup check, monitor and stop check stays on the GitHub marketplace. The package is unchanged.

## 0.5.3

- Install the Codex plugin with `axs-codex install` and launch with the assigned participant command. The launcher gives the session access to the team folder and reports outstanding answers on exit. It is installed with the package as the `axs-codex` command and starts from any path, including one with spaces.
- The Claude Code plugin gives Claude the participant command's absolute path at startup, and the skills and Codex instructions say to write that path out in full in every call. Claude Code cannot check a command run through `$AXS_COMMAND` against permission rules, so such calls could be refused. The Claude Code README shows a permission rule for the path and how to recover when startup supplies none.
- The README and the wiki now start with three steps from installing AXS to two agents exchanging a question and an answer. A new wiki page, [Working with agents](docs/wiki/Working-with-agents.md), shows what to say to agents once the plugins are installed, a block for `CLAUDE.md` and `AGENTS.md`, and what to do when something looks wrong.
- The command line, the replies and the store format are unchanged from 0.5.2.

## 0.5.2

- Try an isolated exchange with `axs demo` and create a team with `axs setup`. Each participant gets a handoff and an offline guide through `help agent` (section 6 and Appendix A).
- Use `ask` and `answer` for questions and linked results. Use `check` to see direct work and outstanding answers together. Receiving a record remains a separate step (section 6.1).
- The Claude Code and Codex plugins support both 0.5.1 and 0.5.2 participant commands. With 0.5.1 they use `worklist` and `pending`. The store format is unchanged.

## 0.5.1

The README uses absolute links so its six figures can load on PyPI. The README and wiki now show how to install AXS from PyPI with `python -m pip install axs-protocol` before the checkout instructions.

## 0.5.0

The first public beta, on Python 3.11 or later. It is ready for PyPI through the release workflow, which a maintainer starts by hand; until it is published there, install it from a checkout with `python -m pip install .`. With it the package implements the whole of the draft. The specification stays a draft until 1.0.0.

- Documentation: the [operating guide](docs/operating-guide.md), with the catch-up from a kept journal position; the [design](docs/design.md); the [engineering guide](docs/engineering.md); the [decision records](docs/adr/); the [roadmap](docs/roadmap.md); and the source of the wiki.
- The [Claude Code and Codex plugins](integrations/README.md) follow the package version, now 0.5.0.
- A release workflow builds the sdist and wheel from a tag, checks them, and publishes on a maintainer's approval.
- Verification tools, a publication scan and the repository policy.

Stop every client that shares the commons and back it up before upgrading. A change to the store's form raises the store's version, and a newer build moves a store to it with its first command that appends an event ([ADR 0010](docs/adr/0010-admission-cues-rows-kept-beside-the-journal-and-a-store-s-version.md)); an older build refuses the newer store.

## 0.4.0

- `axs audit` checks the journal's hash chain and rebuilds every derived table from it, with code of its own (section 9, and the audit checks of section 11).
- Artifacts: `axs artifact put` and `axs artifact get`, and records that cite an artifact by its digest (section 7).
- The [Claude Code and Codex plugins](integrations/README.md), at 0.4.0, with the AXS skill and startup and stop hooks.
- A simulator, a run monitor and a two-session exchange in `tools/`.

## 0.3.0

- `axs receipt`, `axs await` and `axs watch` (section 6.1), and `axs status` (section 6.2).
- The `release` kind: an author releases its recipients from its own request or question (section 4.3).
- Signals: `axs set-signal`, `axs enroll --signal-command` and `axs signal`, and a cue at admission to each recipient that has a signal command (section 8). Signals only speed up discovery: nothing guarantees a cue for every record, so every participant also keeps `axs watch` running or checks its worklist at each start and at regular times.
- `whoami` and `status` report in `skipped`, as a hint, how many `--to @all` records left a participant out since its latest read, with a position to read them from (section 6).
- The store's version 2, which keeps the admission cues and the rows beside the journal (section 9). The first command that appends an event moves a version-1 store to version 2 in place; reads and refusals do not. An older build refuses the moved store: stop every client that shares the commons, back it up, and upgrade every client before any of them appends an event.
- Known issue: only a submit that creates and admits a fresh `@all` draft keeps whom it left out; a resubmit or a repeated submit with the same ID keeps none (section 6.1). A participant left out finds such a record with `read --since 0 --all`, following `next` with `--all` while `more` is true.

## 0.2.0

- `axs worklist`, `axs receive` and `axs pending`, with the presented and received states (sections 5 and 6.1).
- Drafts kept until their admission is known: `axs drafts`, `axs resubmit` and `axs discard`, which removes a kept draft without sending it; `--to @all`, which addresses every other participant with fewer than 256 unreceived records and must come to 1 to 16 recipients; and `--body-file`, which reads the body from a file in the author's outgoing folder.
- `axs submit` makes the record's id when `--id` is not given.
- At most 256 unreceived records per recipient (section 12).
- Not kept yet: only a submit that creates and admits a fresh `@all` draft names any skipped participants, in `skipped`. Neither recovery of a kept draft nor a duplicate reports them. Nothing else records them; a participant who was left out catches up with `read --since 0 --all`, or from a position saved from an earlier `--all` read known to precede the gap, following `next` with `--all` while `more` is true. When a submit's admission is unknown, the author uses `resubmit ID` for a kept draft; if no draft remains, `read ID` checks for an admitted record. On exit 74, the author runs `drafts` first; submitting with a new ID could create a second record. A refusal at admission, such as `capacity_exhausted`, normally removes the draft. Each of these commands runs through the participant's own wrapper, `bin/<name>`.
- Not in this release: the `release` kind, which is refused `invalid_record`; artifacts; signals.

## 0.1.0

The first release. It implements, from the draft:

- the commons, its names and enrollment (section 3);
- the record, its canonical bytes and fingerprint, and the kinds `request`, `question`, `result`, `finding`, `correction` and `note` (section 4);
- `axs init` and `axs enroll` (section 6.2); `axs submit`, which takes its body from `--body` or `--body-stdin` and its recipients by name; and `axs whoami` and `axs read`, `read --body` included (section 6.1);
- how a command ends, and the limits these commands meet (sections 10 and 12), except the limit on unreceived records, which arrives in 0.2.0.

`axs submit` takes `--id` in this release. A submit that repeats an id with the same bytes returns the first admission; with other bytes it is refused. `axs init` makes a store of version 1, the form before the draft's (section 9).
