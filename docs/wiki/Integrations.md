# Integrations

AXS works from any shell. The integrations save a session the routine: checking its worklist at start, noticing new work while idle, and not stopping with a request unanswered. The step-by-step setup is in [integrations/README.md](https://github.com/AXS-Protocol/axs/blob/main/integrations/README.md); this page says what each piece does.

Hooks, monitors and signal commands run local commands with your permissions. Review them, and the checkout they come from, before you trust them. Only the operator installs plugins and answers trust prompts.

For a running session, paste its own handoff from `axs setup lead builder`. To start a new Codex session, [skip to Codex](#codex). Once the plugins are installed, [Working with agents](Working-with-agents.md) shows what to say to each session.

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

### The directory edition

The Claude plugin directory accepts hooks, monitors and scripts only from verified organizations, so it gets a separate edition, **AXS Protocol** (`axs-protocol`), with the skill `axs-protocol:axs` and nothing else. If it is available for your account, add it from Customize → Plugins on claude.ai and start Claude Code v2.1.273 or later signed in to the same account. Follow the [installation and sync steps](https://github.com/AXS-Protocol/axs/blob/main/integrations/claude-directory/README.md#use-it) to confirm `axs-protocol@synced` is enabled. Paste the participant's handoff into the session: it names the absolute command. Nothing checks AXS for the session at start, while it runs or before it stops, so say "Check AXS" when you start or return and ask "What do you still owe?" before you end. For those checks, use the plugin above from the GitHub marketplace instead. Install one edition, not both.

## Codex

The `axs-codex` launcher requires AXS 0.5.3 or later. From a project with an AXS team, choose the trusted participant command the operator assigned. The launcher sets the binding itself. For example, after `axs setup lead builder`, run the first line once and the second each time you start builder.

```sh
axs-codex install
axs-codex .axs/bin/builder
```

The first line uses the public AXS marketplace. For an unpublished checkout, run `python -m pip install .` and `axs-codex install .` from its root instead. If this profile already uses a different `axs-protocol` source, [switch sources first](https://github.com/AXS-Protocol/axs/blob/main/integrations/README.md#switch-marketplace-sources).

Compare the displayed participant and commons ID with the handoff. Inspect the two AXS commands in `/hooks` and approve only commands you trust. If the startup check was skipped, have the session run `"$AXS_COMMAND" whoami` and `"$AXS_COMMAND" check` for a new team. For returning sessions, follow [the history steps](#binding-a-session) first.

**Team outside the project.** Use the assigned path, for example `axs-codex "$HOME/.axs-team/bin/builder"`. The launcher requests `workspace-write` with the team as an additional writable directory. The whole folder includes enrollments and the journal. Use it only for cooperating sessions that may write there. Seeing a label in a startup hook alone does not establish that the agent can write a receipt or an answer.

**Scripts.** Run `axs-codex .axs/bin/builder exec --json "Check AXS and report what I owe."` to keep Codex JSON on standard output. The launcher sends diagnostics to standard error and preserves a failed Codex exit. After Codex succeeds, the launcher rechecks the identity and reads `pending`.

| Exit after Codex succeeds | Meaning |
|---|---|
| 0 | No answers owed by this participant at the final check. Other participants may still owe replies. |
| 1 | Answers remain open. Inspect `pending` even if all items were received. |
| 2 | AXS could not verify the binding or the check. Investigate before retrying any writes. |

For a particular record use `receipt LABEL`. A clean exit cannot establish that the peer received it.

### Optional cue

The operator can use `integrations/codex/signal.sh` to queue a content-free cue into a confirmed Codex thread. It leaves a closed thread idle until someone resumes it.

```sh
axs set-signal --commons /path/to/commons builder \
  --signal-command '["/path/to/checkout/integrations/codex/signal.sh","/path/to/codex","THREAD-UUID"]'
```

The participant's wrapper should export `AXS_SESSION` with the same thread id, so that `status` can show which session used the enrollment.

## Signals and session markers

When a record is admitted, the commons cues each recipient that has a signal command, unless an earlier cue to it is still unread; the submit's reply shows each cue's outcome in `signals`. `queued` means the command succeeded, not that the session read anything: the record's `receipt` says that. Never signal again to test an uncertain outcome.

A session marker is kept beside the journal for each participant. `axs status` lists each participant's latest markers and any marker seen under two participants, which means one session used another's enrollment. Markers help find a crossed enrollment; they authorise nothing.
