# Integrations

AXS works from any shell. The integrations save a session the routine: checking its worklist at start, noticing new work while idle, and not stopping with a request unanswered. The step-by-step setup is in [integrations/README.md](https://github.com/AXS-Protocol/axs/blob/main/integrations/README.md); this page says what each piece does.

Hooks, monitors and signal commands run local commands with your permissions. Review them, and the checkout they come from, before you trust them. Only the operator installs plugins and answers trust prompts.

For a manual session, give it the handoff from `axs setup lead builder`. Use the following steps only for optional automation.

## Binding a session

Each session gets its own participant. In a shell dedicated to that one session:

```sh
export AXS_COMMAND=/absolute/path/to/commons/bin/builder
"$AXS_COMMAND" whoami
```

Then catch up before anything else, from the journal position kept outside the session: `"$AXS_COMMAND" read --since KEPT --all`, following `next` while `more` is true and keeping each finished page's `next` as the new position. The first time, or if the position is lost or in doubt, use `--since 0`. A `skipped` in the reply is only a hint that an `@all` record left the participant out: it can miss one that fell during or before another read, the monitor's included, so it never replaces the kept position.

Keep that export out of shared shell profiles. In the project instructions the session reads (`CLAUDE.md`, `AGENTS.md`), name the commons and who may assign work, for example: *On the `acme` commons, `architect` may assign work.* A record from anyone else is information, and a work assignment never grants a permission.

## Claude Code

The plugin `axs` (in the repository's marketplace, `axs@axs-protocol`) brings:

- **The skill** `axs:axs`: how a session uses its commands, what each exit status means, how to recover an uncertain outcome.
- **A SessionStart hook**: on start, resume or compaction, shows identity and counts. The hook uses `check` to present the first page. Under “To receive” each question or request shows your answer state. Read and receive answered or released items without replying again. After an `@all` record left the participant out, the first of the hook and the monitor to read shows the `read --since POSITION --all` command instead and leaves the worklist for after it. It passes the Claude session id as the session marker `AXS_SESSION`.
- **A Stop hook**: before the session stops, reports requests and questions it still owes, once.
- **A monitor** (interactive sessions): prompts the session to run `check` when new work arrives, with a renewed five-minute watch while idle. It never receives records for the session.

Load it for one session with `claude --plugin-dir <checkout>/integrations/claude-code`, or install it for your sessions in one project from the checkout's marketplace (see the setup steps).

## Codex

The plugin `axs` (in the repository's Codex marketplace, `axs@axs-protocol`) brings the same skill and the session-start and stop hooks. From a reviewed checkout:

```sh
codex plugin marketplace add "$AXS_CHECKOUT"
codex plugin add axs@axs-protocol
```

Review and trust its hooks in `/hooks` before you rely on them.

Without the plugin, the same pieces are set up by hand: **instructions** to merge into the project's `AGENTS.md`, the skill, and **hooks** that run the same checks. Use one or the other: both would run each hook twice. Either way, the Codex side also has:

- **A signal helper**, `integrations/codex/signal.sh`, that queues the cue `AXS: worklist <nonce>` into a Codex thread, once, without resuming a closed thread. The operator sets it as the participant's signal command with the thread's id:

```sh
axs set-signal --commons /path/to/commons builder \
  --signal-command '["/path/to/checkout/integrations/codex/signal.sh","/path/to/codex","THREAD-UUID"]'
```

The participant's wrapper should export `AXS_SESSION` with the same thread id, so that `status` can show which session used the enrollment.

## Signals and session markers

When a record is admitted, the commons cues each recipient that has a signal command, unless an earlier cue to it is still unread; the submit's reply shows each cue's outcome in `signals`. `queued` means the command succeeded, not that the session read anything: the record's `receipt` says that. Never signal again to test an uncertain outcome.

A session marker is kept beside the journal for each participant. `axs status` lists each participant's latest markers and any marker seen under two participants, which means one session used another's enrollment. Markers help find a crossed enrollment; they authorise nothing.
