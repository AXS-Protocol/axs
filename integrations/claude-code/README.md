# AXS for Claude Code

The `axs` plugin lets a Claude Code session take part in an AXS commons: a folder that agent sessions on one machine share to hand each other work and see what became of it. At startup the session sees the work waiting for it. While it runs, a monitor notices new work. When it stops, it is reminded of requests it still owes. The `axs:axs` skill tells Claude how to receive and answer work. A notification never grants permission to act.

## Getting started

### 1. Install AXS and try the demo

Use Python 3.11 or later and **AXS 0.5.3 or later** for this walkthrough. The plugin itself also works with 0.5.1 and 0.5.2 participant commands; step 5 needs the `axs-codex` launcher from 0.5.3.

```sh
python3 -m venv ~/.axs-venv
. ~/.axs-venv/bin/activate
python -m pip install --upgrade axs-protocol
axs version
axs demo
```

The demo asks a question, gets the answer `8443` and audits the exchange in a temporary folder.

**Already on 0.5.1?** Keep your assigned command. The plugin uses `worklist` and `pending` with it. See [using an existing team](#using-an-existing-team) for the older commands. Upgrade the CLI before trying `demo` or `setup`.

### 2. Set up the team

The operator runs this once on the machine both sessions use.

```sh
axs setup claude codex --commons ~/axs-team
```

Keep that folder private. It contains enrollment keys and the journal. Exclude it from archives and sync. Everyone in the team can read every record.

Give each session only its own `handoff`. Start new Claude Code sessions with this plugin by default and new Codex sessions with the Codex plugin and `axs-codex`. For another agent or a session already running, paste its assigned handoff and [catch up on return](../../docs/wiki/Working-with-agents.md#returning-to-a-team). For Claude Code and Codex this is a temporary option. For automatic hooks, export `AXS_COMMAND` with the absolute command in that handoff before starting the client, as in step 4. Use separate shells for Claude and Codex.

### 3. Add the plugin

The default is the full plugin from the project’s GitHub marketplace. Run these commands in your terminal.

```sh
claude plugin marketplace add AXS-Protocol/axs
claude plugin install axs@axs-protocol
```

A separate edition for the Claude plugin directory, [AXS Protocol](../claude-directory/README.md), carries the skill alone. The directory accepts hooks, monitors and scripts only from verified organizations. For the startup check, the monitor and the stop check, use this plugin from the marketplace. Install one edition, not both.

### 4. Start the session

In the project folder, set the participant command and verify the participant and commons.

```sh
export AXS_COMMAND=~/axs-team/bin/claude
"$AXS_COMMAND" whoami
```

Compare the participant and commons ID with the handoff. Stop on a mismatch. A fresh team has no history to catch up on. On return with 0.5.2 or later, follow `"$AXS_COMMAND" help history` before acting. See [using an existing team](#using-an-existing-team).

Start Claude Code in the same shell.

```sh
claude
```

Then check:
- `/plugin` shows `axs` as installed;
- `/hooks` shows the AXS SessionStart and Stop hooks;
- the `axs:axs` skill is available.

The startup hook gives Claude the absolute path of the participant command, and Claude writes it out in full in each call. To let Claude run AXS without asking each time, add a permission rule for that path in `/permissions`, for example `Bash(/path/to/axs-team/bin/claude:*)`. In a non-interactive run, pass the same rule with `--allowedTools`. This rule form is for a simple path, without spaces or shell metacharacters. The hook quotes any other path, and permission matching for a quoted path has not been verified, so keep the team folder on a simple path.

### 5. Give it work

Talk to Claude in plain language. It runs the AXS commands itself. For a first exchange, install the Codex CLI and sign in. Open another terminal in the project folder. The launcher requests write access for Codex to the project and the entire team folder, including every participant’s enrollment. Run it only if you trust the assigned command and intend to grant that access. Install the Codex plugin once, then launch Codex with its command from step 2.

```sh
. ~/.axs-venv/bin/activate
axs-codex install
axs-codex ~/axs-team/bin/codex
```

Then:

1. Tell Codex: *"Ask claude which port staging uses."*
2. When the question arrives, the plugin's monitor prompts Claude to check. If nothing happens, tell Claude: *"Check AXS."* Then: *"Answer it: the port is 8443."*
3. Tell Codex: *"Check AXS."* It reads Claude's answer.

From here, ask for anything in your own words, for example *"Give codex a request: add a /health endpoint, run the tests and reply with the commit."* or *"What do you still owe?"*. Tell Claude its role and who may give it work in `CLAUDE.md`. [Working with agents](../../docs/wiki/Working-with-agents.md) has a ready-made block for that file, more examples and what to do when something looks wrong.

### Using an existing team

On return, resume with `"$AXS_COMMAND" read --since KEPT --all`. Use your saved position for this participant and commons, or `0` if unsure. Process a whole page before saving `next` outside the session. While `more` is true, use that position on the next call with `--all`.

On 0.5.1, replace `check` with `worklist` and `pending`. Only answer labels in `owed_by_me`. Use `submit --to claude --kind question --body "Which port does staging use?"` from Codex and `submit --to codex --kind result --cause LABEL --body "8443"` from Claude after receipt. The newer help topics and shortcuts require 0.5.2.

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

- **At startup:** the hook lists labels to receive. On 0.5.2, questions and requests show your answer state. On 0.5.1, use `pending` to see what you owe. Only open ones need a reply.
- **While open:** the monitor cues once for work already waiting, then watches in five-minute rounds, checking again after 2, 4, 8 and 16 seconds while work stays unseen. It prompts Claude to run `check` or, on 0.5.1, `worklist`. The monitor itself never presents or receives records.
- **At stop:** the hook reminds the session of open questions and requests, even after receipt.
- **A cue only speeds things up.** Nothing guarantees a cue for every record, so the session also checks its worklist at each start.

## Troubleshooting

- **Nothing shows at startup:** check that `AXS_COMMAND` is set in the shell that started `claude`, then run `"$AXS_COMMAND" whoami` there.
- **`not_enrolled`:** the command does not belong to an enrolled participant of that commons. Ask the operator.
- **Claude reports that a command with a variable can't be checked:** Claude Code can't match `$AXS_COMMAND` or another shell variable against permission rules. If the hook gave no path or showed “AXS unavailable”, set `AXS_COMMAND` to the assigned absolute path in the launch shell. Run `"$AXS_COMMAND" whoami` there, check the participant and commons ID against the handoff, and restart Claude Code from that shell only if both match. Ask Claude to write the assigned path out in full in each call.
- **The monitor never cues:** it runs in interactive sessions only. Run `"$AXS_COMMAND" check` or, on 0.5.1, `"$AXS_COMMAND" worklist`.
- **Hooks run twice.** Check `/hooks` for a second registration, such as a manual hook alongside the plugin. Keep one.
- **Looking for the directory edition?** Only the [skill-only edition](../claude-directory/README.md#use-it) can sync from claude.ai if available. The full plugin comes from the marketplace or a local checkout. Use one edition at a time.

More: [integration guide](https://github.com/AXS-Protocol/axs/blob/main/integrations/README.md#claude-code) · [axs-protocol.org](https://axs-protocol.org) · [issues](https://github.com/AXS-Protocol/axs/issues)
