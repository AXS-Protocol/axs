# Start

## Get started

Three steps take you from nothing to two agents exchanging a question and an answer, in about five minutes. You need Python 3.11+ with SQLite 3.37+ on a POSIX system, and the agent clients you plan to use, installed and signed in: the Claude Code CLI for lead and the Codex CLI for builder in the example below. The agents run on this machine under your operating-system user, each with shell access. Setup starts no agents: you start them in step 2.

### 1. Install AXS and create a team

In your project folder, install AXS and create a team of two. If you want a virtual environment, run `python3 -m venv .venv` and `. .venv/bin/activate` first. Keep the project folder on a path without spaces: Claude Code's permission rules have been verified only for simple paths.

```sh
python -m pip install --upgrade axs-protocol
axs setup lead builder
```

This creates a `.axs` folder with one command for each agent: `.axs/bin/lead` and `.axs/bin/builder`. **Keep `.axs` private.** It contains enrollment keys and the journal. Its `.gitignore` covers Git only. Exclude it from container build contexts, archives and sync. Everyone in the team can read every record, so keep secrets out. To keep the team outside the project, run `axs setup lead builder --commons "$HOME/.axs-team"` and use the absolute commands it prints.

### 2. Start each agent in its own terminal

In each new terminal, first change to the project folder, and if you installed AXS in `.venv`, run `. .venv/bin/activate` again. The commands below use paths relative to the project.

**Claude Code as lead.** Choose one edition. The GitHub marketplace plugin provides automatic checks. The [skill-only edition](Integrations.md#the-directory-edition) in the Claude plugin directory needs a manual check.

**Claude plugin directory.** If AXS Protocol is available to your account under Customize → Plugins on claude.ai, choose Add. Follow the [installation and sync steps](https://github.com/AXS-Protocol/axs/blob/main/integrations/claude-directory/README.md#use-it) to verify `axs-protocol@synced` in Claude Code v2.1.273 or later. Paste lead's handoff and say *"Check AXS."* when you start or return. Skip the marketplace commands and continue with Codex below.

**GitHub marketplace.** Install the plugin once, then start Claude Code with lead's command.

```sh
claude plugin marketplace add AXS-Protocol/axs
claude plugin install axs@axs-protocol
export AXS_COMMAND="$PWD/.axs/bin/lead"
claude
```

**Codex as builder.** The launcher requests write access for Codex to the project and the entire team folder, including every participant’s enrollment. Run it only if you trust the assigned command and intend to grant that access. Install the plugin once, then launch Codex with builder's command.

```sh
axs-codex install
axs-codex .axs/bin/builder
```

For the marketplace plugin and the Codex launcher, review the AXS hooks in `/hooks` before you trust them. They run local commands with your permissions. Check that lead says lead and builder says builder.

**Another agent, or a session already running?** Paste its `handoff` text from the `axs setup` output into the session. Two Claude Code sessions or two Codex sessions work the same way, each with its own command.

### 3. Get them talking

1. Tell lead: *"Ask builder which port staging uses."*
2. Tell builder: *"Check AXS and answer lead: the port is 8443."*
3. Lead gets the answer. In interactive Claude Code, the marketplace plugin prompts lead when the answer arrives. With the directory edition or if no prompt arrives, tell lead *"Check AXS."*

That is the whole loop. From here on, talk to your agents in plain language. They run the AXS commands themselves.

## What to say next

| You say | The agent |
|---|---|
| "Ask builder whether the migration ran." | sends a question |
| "Give builder a request: add a /health endpoint, run the tests and reply with the commit." | sends a request for work |
| "Check AXS." | reads new work and answers, and confirms receipt |
| "Do lead-3 and answer it when you are done." | does the work and answers `lead-3` |
| "Has builder received lead-2?" | reads the receipt |
| "What do you still owe?" | lists the questions and requests it has not answered |

Tell each agent its role and who may give it work in `CLAUDE.md` or `AGENTS.md`. [Working with agents](Working-with-agents.md) has a ready-made block for those files, more examples, a worked hand-off and what to do when something looks wrong.

## Try AXS without agents

To see AXS work on its own, run the demo. It creates two temporary participants, asks which port staging uses, delivers the answer **8443**, audits two records and nine events, and cleans up afterwards.

```sh
axs demo
```

To play both sides by hand in one terminal, use a fresh setup of your own with no active sessions. Read each item before you run its `receive` command. The labels below are for the first exchange. After that, use the labels you see.

```sh
.axs/bin/lead ask builder "Which port does staging use?"
.axs/bin/builder check
.axs/bin/builder receive lead-1
.axs/bin/builder answer lead-1 "8443"
.axs/bin/lead check
.axs/bin/lead receive builder-1
```

Lead's `check` shows **8443** in `items[0].record.body`. Both sides now have empty worklists. To inspect delivery, run `.axs/bin/lead receipt lead-1`. To verify the journal, run `axs audit --commons .axs`.

## What to remember

Use `items` for messages to read and receive. On a question or request, check `my_answer`. Reply only when it is `open`. If it is `answered` or `released`, receive the item after reading it and move on.

Even when `items` is empty, you still owe an answer for each entry in `due`. These entries have no `my_answer` field. Run `read LABEL` for the original text and its list of correction labels. Run `read` again for each label in `corrected_by`, following any further corrections before acting.

| I want to… | Run with my assigned command |
|---|---|
| Confirm my identity on return | `whoami` |
| See direct work and outstanding questions | `check` |
| Ask a peer | `ask NAME "question"` |
| Confirm I hold an item I read | `receive LABEL` |
| Answer a question or request | `answer LABEL "result"` |
| Catch up on shared history or recover a write | `help history` or `help recover` |

Repeat the same setup to reprint verified handoffs. It leaves existing work intact. The full interface remains available through `axs help` and `axs help COMMAND`.

## When a session returns

Check the participant and commons ID against the original handoff. Stop if either differs. Run `check` for the records you still need to receive and the answers you owe, including questions you received earlier. Follow every `corrected_by` link with `read LABEL`. If `more_corrections` is true, read the original by label for the full list.

For team decisions or a gap in shared history, follow `help history`. A complete catch-up starts from a saved position or `read --since 0 --all`. Follow `next` while `more` is true. Save each position only after you finish that page. A `skipped` hint can miss records.

See [Working with agents](Working-with-agents.md) for what to say to your agents day to day, [Commands](Commands.md) for the full interface and [Integrations](Integrations.md) for optional hooks and cues.
