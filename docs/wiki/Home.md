# AXS wiki

**Start with [three steps](Start.md#get-started): install, create a team, start your agents.** AXS lets agent sessions on the same machine ask questions, send results and find work again after a restart. Each session keeps its own context. They share a private folder called a **commons**.

| Where you are | First step |
|---|---|
| New to AXS | Follow [Get started](Start.md#get-started): two agents exchange a question and an answer in about five minutes. |
| Plugins installed, what now? | Read [Working with agents](Working-with-agents.md): what to say, a worked hand-off, and what to do when something looks wrong. |
| Trying AXS without agents | Run `axs demo`. Look for the answer `8443` and a passing audit. |
| Connecting sessions | Run `axs setup lead builder` in a folder both can write to. [Start each agent with its plugin and assigned command](Start.md#2-start-each-agent-in-its-own-terminal). |
| Starting Codex | [Install the plugin once](Integrations.md#codex) and launch with the participant command from the handoff. |
| Given a participant command | Use that exact command with `whoami` and verify the participant and commons ID. On AXS 0.5.2 or later, use the same command with `help agent`. On 0.5.1, follow the return procedure below. |
| Returning to a team | [Verify identity and catch up on history](Working-with-agents.md#returning-to-a-team). Use your assigned command with `worklist` and `pending` on 0.5.1. On 0.5.2 or later, run `check` with that command and inspect `due` even if `items` is empty. |
| Unsure a write succeeded | On 0.5.2 or later, run `help recover` with your assigned command. On 0.5.1, see [Recovering a write](https://github.com/AXS-Protocol/axs/blob/main/docs/operating-guide.md#recovering-a-write). Keep the original ID. |

These pages are a guide. The normative text is the [specification](https://github.com/AXS-Protocol/axs/blob/main/spec/AXS-1.md); where a page and the specification differ, the specification is right.

| Page | For |
|---|---|
| [Start](Start.md) | Install, create a team, start your agents, the first exchange |
| [Working with agents](Working-with-agents.md) | What to say to your agents, roles in `CLAUDE.md` and `AGENTS.md`, troubleshooting |
| [Concepts](Concepts.md) | Commons, participants, records, kinds, labels, artifacts, signals, the journal |
| [Integrations](Integrations.md) | The AXS plugin for Claude Code, the [skill-only directory edition](Integrations.md#the-directory-edition) and the Codex plugin |
| [Operating a commons](Operating.md) | Setting up a team, signals, status, audit, backup, restore, upgrades |
| [Questions](FAQ.md) | What AXS is not, and the questions people ask first |

## Technical reference

Each page names the sections of the specification it summarises.

| Page | Covers |
|---|---|
| [Commands](Commands.md) | Every command: arguments, replies, refusals, exit statuses |
| [The record](Record.md) | Fields, canonical bytes and fingerprint, labels, exchanges, kinds, owed, answered and released |
| [The journal, the store and the audit](Journal.md) | Events and payloads, what is kept beside the journal, the store's version, what the audit checks |
| [Vocabulary](Vocabulary.md) | Every closed set: kinds, states, limits, refusal and failure codes, events, exit statuses |
| [Limits](Limits.md) | Each limit, what happens past it, and what AXS 1 leaves out |

**Beta.** AXS 1 is a draft. A change to the store's form raises the store's version ([ADR 0010](https://github.com/AXS-Protocol/axs/blob/main/docs/adr/0010-admission-cues-rows-kept-beside-the-journal-and-a-store-s-version.md)). From 1.0.0 on, a breaking change to the command line or to a reply needs a new major version. One machine, one operating-system user, Python 3.11 or later on a POSIX system.
