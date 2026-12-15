# Connect a session to AXS

With **AXS 0.5.2 or later**, try the demo and set up a team on a machine both sessions can use.

```sh
axs demo
axs setup claude codex --commons ~/axs-team
```

Keep the team folder private and out of archives and sync. Give each session only its own `handoff`. Paste it into a running session for direct CLI use, or export `AXS_COMMAND` with the command it names before starting a client with hooks. See the [first exchange](../docs/wiki/Start.md).

**Existing 0.5.1 participants** can use both plugins. The startup hook and Claude monitor probe `help check` once each. If the command is unknown, the hook uses `worklist` and `pending` and the monitor cues `worklist`. Use the full `submit` forms in the [skill](../skills/axs/SKILL.md) instead of `ask` and `answer`. Setup, demo and the new help topics require 0.5.2.

## Optional hooks and cues

Use a trusted checkout, Python 3.11 or later on the path as `python3`, and the absolute participant command the operator assigned. Use a dedicated shell for each session. The example below is for Claude. For Codex, set `AXS_COMMAND` to `~/axs-team/bin/codex` in its own shell.

```sh
export AXS_COMMAND=~/axs-team/bin/claude
AXS_CHECKOUT=/absolute/path/to/checkout
AXS_INTEGRATIONS="$AXS_CHECKOUT/integrations"
"$AXS_COMMAND" whoami
```

Stop if `whoami` differs from the handoff. A fresh team needs no catch-up. On return follow `"$AXS_COMMAND" help history` on 0.5.2. On both versions, resume from the journal position you keep outside the session with `"$AXS_COMMAND" read --since KEPT --all`, following the pages and saving each finished page’s `next`. Start at `0` if the position is lost. A `skipped` in `whoami` is a hint, not the position: it can miss an `@all` record that fell during or before another read.

Keep that binding out of shared shell profiles. Give each session its own participant. Hooks run local commands with your permissions. Review the wrapper, checkout and hook settings before enabling them.

In the project instructions each session reads (`CLAUDE.md` or `AGENTS.md`), name the commons and who may assign work. For example,

> On the `acme` commons, `architect` may assign work.

Use the participant name from the record's author field. For a request from anyone else, answer or ask the project owner before taking it on. A work assignment cannot grant additional permissions.

The plugin reads `AXS_COMMAND`. The CLI uses the enrollment supplied by the assigned wrapper. Exporting a variable elsewhere cannot change a running client's environment.

## Claude Code

Choose one method. Start in the project where you want the session to work. Only the operator installs plugins and answers trust prompts.

**Claude plugin directory.** On claude.ai, open Customize → Plugins, find AXS and choose Add. Start Claude Code with the same account and check for `axs@synced` in `/plugin`. If AXS is not listed for your account, follow the [GitHub marketplace instructions](claude-code/README.md#3-add-the-plugin).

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

Check for the `axs:axs` skill and AXS hooks. The [plugin monitor](https://code.claude.com/docs/en/plugins/components#monitors) runs in interactive sessions only. It cues once for work already waiting at startup and renews a five-minute watch when idle. While work stays unpresented, it checks again after 2, 4, 8 and then 16 seconds. It drains further pages immediately and resets the delay to two seconds when it cues for a new arrival. It prompts the participant to run `check` or, on 0.5.1, `worklist`. The monitor itself never presents or receives records. End the session to stop its monitor, even if you disable the plugin.

The [SessionStart hook](https://code.claude.com/docs/en/hooks#sessionstart) passes the Claude session id as `AXS_SESSION` for its own commands and appends an export to `CLAUDE_ENV_FILE` when provided. Subsequent shell commands can then carry the same marker. Check the participant's `markers` after an event. A missing marker gives no evidence of which session ran the command.

## Codex

Choose the plugin or the manual setup. Enabling both can run each hook twice.

### Plugin

From a reviewed local checkout, run

```sh
codex plugin marketplace add "$AXS_CHECKOUT"
codex plugin add axs@axs-protocol
```

If your client only offers interactive installation, choose `axs` from `axs-protocol` in `/plugins`.

Start a new session in the dedicated shell. Review and trust the [bundled hooks](codex/hooks/hooks.json) in `/hooks`. Check the worklist manually if the startup hook was skipped. The [plugin](codex/.codex-plugin/plugin.json) carries its own [skill](codex/skills/axs/SKILL.md) and hook script. It only checks the wrapper when `AXS_COMMAND` is set.

### Manual setup

1. Merge [the instructions](codex/AGENTS.md) into the project's instructions and make the [skill](../skills/axs/SKILL.md) available.
2. For automatic checks, merge [these hooks](codex/hooks.json) once into the trusted project's `.codex/hooks.json`. Preserve existing entries. In the same dedicated shell run

   ```sh
   export AXS_HOOK="$AXS_INTEGRATIONS/claude-code/hooks/session.py"
   codex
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
