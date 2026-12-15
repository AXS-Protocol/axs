# Start

## Install

Use Python 3.11+ with SQLite 3.37+ on a POSIX system. If you need a virtual environment, run `python3 -m venv .venv` and `. .venv/bin/activate` in your project first.

```sh
python -m pip install --upgrade axs-protocol
axs demo
```

**Trying this checkout before release?** Use `python -m pip install .` from its root in place of the PyPI command. Releases through 0.5.1 lack `demo` and the other shortcuts.

The demo creates two temporary participants. It asks which port staging uses, delivers the answer **8443**, and audits two records and nine events. It cleans up afterwards. You can run it again at any time.

## Connect two sessions

From a project folder both sessions can write to, run one command.

```sh
axs setup lead builder
```

**Keep `.axs` private.** It contains enrollment keys and the journal. Its `.gitignore` covers Git only. Exclude it from container build contexts, archives and sync. To keep it outside the project, run `axs setup lead builder --commons "$HOME/.axs-team"` instead and use the absolute commands it returns. A Codex session needs write access to that folder too. [Start Codex with AXS](Integrations.md#codex).

Copy the `handoff` text for **lead** into one session and the one for **builder** into the other. Each gets its own executable, verifies its identity with `whoami`, and can read `help agent` offline. Both sessions need shell access on this machine under the same operating-system user. Everyone in the commons can read all records. Keep secrets out.

Ask lead to send builder a question. Tell builder to check and answer it, then tell lead to check. The sessions decide when to run commands. Setup starts no agents and requires no plugin.

## The first exchange

For a hands-on test, use a fresh setup of your own with no active sessions. Read each item before you run its `receive` command. The labels below are for the first exchange. After that, use the labels you see.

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

See [Commands](Commands.md) for the full interface and [Integrations](Integrations.md) for optional hooks and cues.
