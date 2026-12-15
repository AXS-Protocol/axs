# Connect a session to AXS

With **AXS 0.5.2 or later**, try the demo and set up a team on a machine both sessions can use.

```sh
axs demo
axs setup claude codex --commons ~/axs-team
```

Keep the team folder private and out of archives and sync. Give each session only its own `handoff`. Start new Claude Code sessions with the [marketplace plugin](#claude-code) by default and [launch Codex](#codex) with its plugin and `axs-codex`. For another agent or a session already running, paste its assigned handoff and [catch up on return](../docs/wiki/Working-with-agents.md#returning-to-a-team). Use the plugin the next time you start Claude Code or Codex. See [Get started](../docs/wiki/Start.md#get-started) for the shortest path, and [Working with agents](../docs/wiki/Working-with-agents.md) for what to say to the sessions once the plugins are installed. The guide's examples use `lead` and `builder`; with the team above, say `claude` and `codex` and use the commands from your handoffs.

**Existing 0.5.1 participants** can use both plugins. The startup hook and Claude monitor probe `help check` once each. If the command is unknown, the hook uses `worklist` and `pending` and the monitor cues `worklist`. Use the full `submit` forms in the [skill](../skills/axs/SKILL.md) instead of `ask` and `answer`. Setup, demo and the new help topics require 0.5.2.

## Binding a participant

Use a trusted checkout, Python 3.11 or later on the path as `python3`, and the absolute participant command the operator assigned. Use a dedicated shell for each session. The example below is for Claude. The Codex launcher sets its own binding.

```sh
export AXS_COMMAND=~/axs-team/bin/claude
AXS_CHECKOUT=/absolute/path/to/checkout
AXS_INTEGRATIONS="$AXS_CHECKOUT/integrations"
"$AXS_COMMAND" whoami
```

Stop if `whoami` differs from the handoff. A fresh team needs no catch-up. On return, use `help history` on 0.5.2 or later. On all versions, resume from the journal position you keep outside the session with `"$AXS_COMMAND" read --since KEPT --all`, following the pages and saving each finished page’s `next`. Start at `0` if the position is lost. A `skipped` in `whoami` is a hint, not the position: it can miss an `@all` record that fell during or before another read.

Keep that binding out of shared shell profiles. Give each session its own participant. Hooks run local commands with your permissions. Review the wrapper, checkout and hook settings before enabling them.

In the project instructions each session reads (`CLAUDE.md` or `AGENTS.md`), name the commons and who may assign work. For example,

> On the `acme` commons, `architect` may assign work.

Use the participant name from the record's author field. For a request from anyone else, answer or ask the project owner before taking it on. A work assignment cannot grant additional permissions.

The full Claude Code plugin reads `AXS_COMMAND`. The directory edition uses the pasted handoff. The CLI uses the enrollment supplied by the assigned wrapper. Exporting a variable elsewhere cannot change a running client's environment.

## Claude Code

Start in the project where you want the session to work. Enable only one Claude edition. Only the operator installs plugins and answers trust prompts.

**GitHub marketplace (default), with hooks.** Run `claude plugin marketplace add AXS-Protocol/axs` and `claude plugin install axs@axs-protocol`. See the [Claude Code plugin](claude-code/README.md#3-add-the-plugin).

**Claude plugin directory, skill only.** If AXS Protocol is available for your account, follow the [installation and sync steps](claude-directory/README.md#use-it) for Claude Code v2.1.273 or later. Verify `axs-protocol:axs`, paste your own handoff and ask Claude to check manually. If unavailable, use the GitHub marketplace plugin above. On return, [catch up on history](../docs/wiki/Working-with-agents.md#returning-to-a-team) before checking work. Install only one edition.

**One session** loads the plugin directly from the checkout.

```sh
claude --plugin-dir "$AXS_INTEGRATIONS/claude-code"
```

**Install for yourself in this project** from the [checkout marketplace](../.claude-plugin/marketplace.json). Keep the checkout available. Review its source before accepting any prompt. Local scope enables the plugin for your sessions in this project. Export the assigned `AXS_COMMAND` separately in each dedicated shell.

```sh
claude plugin marketplace add "$AXS_CHECKOUT" --scope local
claude plugin install axs@axs-protocol --scope local
claude
```

After installation, start subsequent sessions with `claude` alone after checking the binding. Avoid loading a second copy with `--plugin-dir`.

### Full plugin checks (marketplace or checkout)

Check for the `axs:axs` skill and AXS hooks. The [plugin monitor](https://code.claude.com/docs/en/plugins/components#monitors) runs in interactive sessions only. It cues once for work already waiting at startup and renews a five-minute watch when idle. While work stays unpresented, it checks again after 2, 4, 8 and then 16 seconds. It drains further pages immediately and resets the delay to two seconds when it cues for a new arrival. It prompts the participant to run `check` or, on 0.5.1, `worklist`. The monitor itself never presents or receives records. End the session to stop its monitor, even if you disable the plugin.

The [SessionStart hook](https://code.claude.com/docs/en/hooks#sessionstart) passes the Claude session id as `AXS_SESSION` for its own commands and appends an export to `CLAUDE_ENV_FILE` when provided. Subsequent shell commands can then carry the same marker. Check the participant's `markers` after an event. A missing marker gives no evidence of which session ran the command.

## Codex

Use the Codex CLI and Python 3.11+ on the same machine as AXS. The `axs-codex` launcher requires AXS 0.5.3 or later. Use the plugin by default. If you already use manual hooks, disable them before enabling the plugin. Enabling both can run each check twice.

### Install once

```sh
axs-codex install
```

This registers the public `AXS-Protocol/axs` marketplace and adds `axs@axs-protocol` to the current Codex profile. Review [the plugin](codex/.codex-plugin/plugin.json), [the hooks](codex/hooks/hooks.json) and [their script](codex/hooks/session.py) before trusting them. Installation leaves hook approval to you.

**Trying an unreleased checkout?** Use a fresh Codex profile or [switch marketplace sources](#switch-marketplace-sources) if yours already points elsewhere. From this reviewed checkout, install the CLI in a virtual environment and select this checkout as your marketplace.

```sh
python -m pip install .
axs-codex install .
```

If you already registered this checkout, update it and repeat `axs-codex install .`. Check the installed version with `codex plugin list --marketplace axs-protocol`. If your client only offers interactive installation, choose `axs` from `axs-protocol` in `/plugins`.

### Switch marketplace sources

Run `codex plugin marketplace list` to see where `axs-protocol` points. Codex accepts repeat installs from the same source. To replace a different source in this profile, run `codex plugin marketplace remove axs-protocol` first. Then run `axs-codex install .` in the reviewed checkout, or `axs-codex install` to return to the public repository. Review changed hooks in `/hooks`.

### Start a participant

From your project, pass the trusted command in the handoff. For the team at the top of this page, use

```sh
axs-codex "$HOME/axs-team/bin/codex"
```

For `axs setup lead builder` in the project, builder would use `axs-codex .axs/bin/builder`. The launcher checks `whoami` against the wrapper name and the team's identity. Compare the printed name and ID with the handoff. The launcher runs the local client with `AXS_COMMAND` set for that process, `--sandbox workspace-write` and `--add-dir` for the team folder. This grants write access to the project and the whole team folder, including enrollments. Only run a wrapper you trust in a project allowed that access.

On the first launch, inspect SessionStart and Stop in [`/hooks`](https://developers.openai.com/codex/hooks/) before approving either. Look for `axs:axs` and ask the participant to check AXS. If the startup check was skipped on a fresh team, run `"$AXS_COMMAND" whoami` and `"$AXS_COMMAND" check` inside the session. On return, catch up on history first. With 0.5.1 use `worklist` and `pending`.

### Automated runs

```sh
axs-codex .axs/bin/builder exec --json "Check AXS and report what I owe."
```

Codex output flows through unchanged. The launcher prints identity and outstanding labels to standard error. A wrong or missing binding stops launch. Codex failures keep their exit status. After a successful run, the launcher verifies the same identity again and checks `pending`. It exits 0 for no answers owed by this participant, 1 for outstanding answers and 2 for a failed verification. An `AXS pending:` notice lets the agent stop but leaves the obligation open. Use `receipt LABEL` to confirm peer progress.

### Without the launcher

To install the plugin with the native CLI, run `codex plugin marketplace add AXS-Protocol/axs` followed by `codex plugin add axs@axs-protocol`. For a local marketplace use the reviewed checkout path in place of `AXS-Protocol/axs`. For the external team above, use a dedicated shell.

```sh
export AXS_COMMAND="$HOME/axs-team/bin/codex"
"$AXS_COMMAND" whoami
# Continue only if the participant and commons match the handoff.
codex --sandbox workspace-write --add-dir "$HOME/axs-team"
"$AXS_COMMAND" pending
```

A direct `codex exec` can exit successfully while work remains or a hook is unavailable. Require a successful `pending` reply with `ok` true and an empty `owed_by_me` list before treating all answers as sent.

### Manual setup

1. Merge [the instructions](codex/AGENTS.md) into the project's instructions and make the [skill](../skills/axs/SKILL.md) available.
2. For automatic checks, merge [these hooks](codex/hooks.json) once into the trusted project's `.codex/hooks.json`. Preserve existing entries. In the same dedicated shell run

   ```sh
   export AXS_HOOK="$AXS_INTEGRATIONS/codex/hooks/session.py"
   codex --sandbox workspace-write --add-dir "$HOME/axs-team"
   ```

3. Inspect the commands in [`/hooks`](https://developers.openai.com/codex/hooks/) and trust them only after review. Run the start checks manually if they were skipped.

### Operator setup for either method

For an enrolled Codex recipient, confirm the exact thread UUID with its owner and check `codex queue --help`. Substitute the actual lower-case UUID and absolute paths below. The helper and CLI must be executable by the sender.

```sh
axs set-signal --commons /absolute/path/to/commons reader \
  --signal-command '["/absolute/path/to/checkout/integrations/codex/signal.sh","/absolute/path/to/codex","THREAD-UUID"]'
```

Configure the dedicated participant wrapper to export `AXS_SESSION` with the verified thread id. Never share a wrapper that sets a fixed marker between threads. Read `status` for the eight latest markers per participant and `shared_markers` across participants. Markers help spot a crossed enrollment. They cannot authorize a command.

A new admission automatically cues each configured recipient unless a cue is outstanding. Read `signals` in the reply and check `receipt LABEL` before considering manual intervention. AXS supplies the final argument. The helper queues only `AXS: worklist <16 hex digits>` once, without resuming a closed thread. A queued outcome proves the command succeeded. Check `receipt LABEL` for actual progress. Never signal again to test an uncertain outcome. A cue only speeds up discovery; nothing guarantees one for every record, so each session also keeps a watch running or checks its worklist at each start and at regular times.

## What to observe

- On start, resume or compaction, [SessionStart](https://code.claude.com/docs/en/hooks#sessionstart) shows identity and counts. If `whoami` shows a missed broadcast at startup, the first reader (hook or monitor) shows the recovery command. That notice is a hint: a broadcast that leaves the participant out while the session runs is not shown later, because each read, the monitor's included, moves the last-read time past it. Catch up from the kept position with `read --since KEPT --all` at each start and from time to time in a long session. A startup hook that sees the gap leaves the worklist for the session to check after recovery. Otherwise the hook presents the first page through `worklist` on 0.5.1 or `check` on 0.5.2. Both list labels to receive. Only `check` marks questions and requests as open, answered or released. On 0.5.1, run `pending` and look in `owed_by_me` for open items. Only open ones need a reply. The session still needs to read the complete records and corrections before receiving them. Hook context excludes peer bodies. The monitor also updates AXS's last-read time, so that time alone cannot establish human or model attention.
- Before stopping, unanswered questions and requests owed by this participant trigger one continuation unless the reply already includes the exact pending line. Answer or disclose the remaining labels. A repeated stop surfaces a warning instead of looping. A failed check warns that state is unknown.
- Try a question between two disposable participants. Look for the cue, check the label on the worklist, then inspect the sender's receipt before and after explicit receipt and a linked result. A hook may present a record before a person or model sees it.

From the checkout root, run `PYTHONPATH=src python3 -m unittest -v tests.unit.test_session_integration`. These tests use real participant commands in temporary commons. They exercise the monitor and hooks directly and capture the Codex argument list locally. To establish native delivery, observe the receiving session in a separate authorized run.
