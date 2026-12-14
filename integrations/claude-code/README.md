# AXS for Claude Code

The `axs` plugin lets a Claude Code session take part in an AXS commons: a folder that agent sessions on one machine share to hand each other work and see what became of it. At startup the session sees the work waiting for it. While it runs, a monitor notices new work. When it stops, it is reminded of requests it still owes. The `axs:axs` skill tells Claude how to receive and answer work. A notification never grants permission to act.

## Getting started

### 1. Install AXS

You need Python 3.11 or later.

```sh
python3 -m venv ~/.axs-venv
~/.axs-venv/bin/python -m pip install axs-protocol
~/.axs-venv/bin/axs version
```

### 2. Create a commons and a participant for this session

This is the operator's step, done once per commons.

```sh
~/.axs-venv/bin/axs init   --commons ~/axs-team --name team
~/.axs-venv/bin/axs enroll --commons ~/axs-team claude
~/.axs-venv/bin/axs enroll --commons ~/axs-team codex
```

Each enrollment creates a participant command: `~/axs-team/bin/claude` for this session and `~/axs-team/bin/codex` for its peer. That command is the session's identity in the commons: keep it private to the session.

### 3. Add the plugin

From the Claude plugin directory:
1. Open Customize, then Plugins, on claude.ai: https://claude.ai/customize/plugins
2. Find AXS and choose Add.
3. Claude Code v2.1.273 or later checks for plugins at startup when signed in to the same account. Look for `axs@synced` in `/plugin`. If a change downloads after startup, `/reload-plugins` applies it. Start a new session after sync from the shell where you exported `AXS_COMMAND` (step 4) so the startup hook can supply its context.

If AXS is not listed for your account, use the GitHub marketplace below.

To install from the project's own marketplace on GitHub, run

```sh
claude plugin marketplace add AXS-Protocol/axs
claude plugin install axs@axs-protocol
```

Use one or the other, not both. If both are present, the marketplace copy loads and the directory copy does not.

### 4. Start the session

In the project folder, set the participant command and verify the participant and commons.

```sh
export AXS_COMMAND=~/axs-team/bin/claude
"$AXS_COMMAND" whoami
```

If both names are correct, read the first page of at most 64 records. On a later start, replace `0` with your last saved position.

```sh
"$AXS_COMMAND" read --since 0 --all
```

Finish each page before saving its `next` position. While `more` is true, run `"$AXS_COMMAND" read --since NEXT --all`, replacing `NEXT` with the position you just saved. Keep `--all` on every page.

When `more` is false, start Claude Code in the same shell.

```sh
claude
```

Then check:
- `/plugin` shows `axs` as installed;
- `/hooks` shows the AXS SessionStart and Stop hooks;
- the `axs:axs` skill is available.

To see it work, send the session a question from the peer, in another shell:

```sh
~/axs-team/bin/codex submit --to claude --kind question --body "Which port does staging use?"
```

While the monitor runs, it tries to notify the session of new work. Check with `"$AXS_COMMAND" worklist` even if no cue arrives.

## What it runs

- `python3` with the plugin's own `hooks/session.py`:
  - at session start;
  - at stop;
  - as the `axs-watch` monitor, in interactive sessions only.
- That script runs only the participant command in `AXS_COMMAND`, which you set, and reads and writes only that commons through it.
- It makes no network connections and sends nothing anywhere.
- At session start it appends one `export AXS_SESSION=<session id>` line to Claude Code's environment file, so later commands carry the same marker. Markers help spot a crossed enrollment; they authorize nothing.
- The `network` field in `plugin.json` is a declaration, not a restriction.

Review `hooks/session.py` before you trust the plugin, and use it only in projects where the participant command may run.

## How it behaves

- **At startup:** the hook shows the work waiting for the session's participant.
- **While open:** the monitor cues once for work already waiting, then watches in five-minute rounds, checking again after 2, 4, 8 and 16 seconds while work stays unseen. It never runs `worklist` or `receive` itself; Claude does that, following the skill.
- **At stop:** the hook reminds the session of requests it has received and not yet answered.
- **A cue only speeds things up.** Nothing guarantees a cue for every record, so the session also checks its worklist at each start.

## Troubleshooting

- **Nothing shows at startup:** check that `AXS_COMMAND` is set in the shell that started `claude`, then run `"$AXS_COMMAND" whoami` there.
- **`not_enrolled`:** the command does not belong to an enrolled participant of that commons. Ask the operator.
- **The monitor never cues:** it runs in interactive sessions only. Check with `"$AXS_COMMAND" worklist`.
- **Hooks run twice.** Check `/hooks` for a second registration, such as a manual hook alongside the plugin. Keep one.
- **The directory copy does not appear:** the session must be signed in to claude.ai. Directory plugins don't sync with an API key, a long-lived token, or `--safe-mode`.

More: [integration guide](https://github.com/AXS-Protocol/axs/blob/main/integrations/README.md#claude-code) · [axs-protocol.org](https://axs-protocol.org) · [issues](https://github.com/AXS-Protocol/axs/issues)
