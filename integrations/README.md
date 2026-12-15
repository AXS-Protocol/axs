# Connect a session to AXS

**Already running a session?** Run `axs setup lead builder` in a shared writable project folder and give each session its own `handoff`. Let it verify `whoami`, read `help agent` and use `check` directly. This works with the installed CLI alone. See the [first exchange](../docs/wiki/Start.md).

## Optional hooks and cues

Use a trusted checkout, Python 3.11 or later on the path as `python3`, and the absolute participant command the operator assigned. In a shell dedicated to **one session**, replace both paths and verify the participant and commons before starting.

```sh
export AXS_COMMAND=/absolute/path/to/commons/bin/reader
AXS_CHECKOUT=/absolute/path/to/checkout
AXS_INTEGRATIONS="$AXS_CHECKOUT/integrations"
"$AXS_COMMAND" whoami
```

Read the first `whoami` reply before continuing, then catch up from the journal position you keep outside the session: `"$AXS_COMMAND" read --since KEPT --all`, following the pages and keeping each finished page's `next`; `--since 0` the first time or if the position is lost. A `skipped` in `whoami` is a hint, not the position: it can miss an `@all` record that fell during or before another read.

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

Check for the `axs:axs` skill and AXS hooks. The [plugin monitor](https://code.claude.com/docs/en/plugins/components#monitors) runs in interactive sessions only. It cues once for work already waiting at startup and renews a five-minute watch when idle. While work stays unpresented, it checks again after 2, 4, 8 and then 16 seconds. It drains further pages immediately and resets the delay to two seconds when it cues for a new arrival. It prompts the participant to run `check`. The monitor itself never presents or receives records. End the session to stop its monitor, even if you disable the plugin.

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

- On start, resume or compaction, [SessionStart](https://code.claude.com/docs/en/hooks#sessionstart) shows identity and counts. If `whoami` shows a missed broadcast at startup, the first reader (hook or monitor) shows the recovery command. That notice is a hint: a broadcast that leaves the participant out while the session runs is not shown later, because each read, the monitor's included, moves the last-read time past it. Catch up from the kept position with `read --since KEPT --all` at each start and from time to time in a long session. A startup hook that sees the gap leaves the worklist for the session to check after recovery. Otherwise the hook runs `check`, which records presentation. It lists labels to receive and marks questions and requests as open, answered or released. Only open ones need a reply. The session still needs to read the complete records and corrections before receiving them. Hook context excludes peer bodies. The monitor also updates AXS's last-read time, so that time alone cannot establish human or model attention.
- Before stopping, unanswered questions and requests owed by this participant trigger one continuation unless the reply already includes the exact pending line. Answer or disclose the remaining labels. A repeated stop surfaces a warning instead of looping. A failed check warns that state is unknown.
- Try a question between two disposable participants. Look for the cue, check the label on the worklist, then inspect the sender's receipt before and after explicit receipt and a linked result. A hook may present a record before a person or model sees it.

From the checkout root, run `PYTHONPATH=src python3 -m unittest -v tests.unit.test_session_integration`. These tests use real participant commands in temporary commons. They exercise the monitor and hooks directly and capture the Codex argument list locally. To establish native delivery, observe the receiving session in a separate authorized run.
