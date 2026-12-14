# AXS wiki

AXS, the Agent Cross-Session Protocol, is a protocol for AI agents; its primary use case is coding agents (Claude Code, Codex and others) working as one team on one machine. Their sessions share one folder, the **commons**. Each session keeps its own context; the commons keeps the records they address to each other, and tells each author what became of them.

These pages are a guide. The normative text is the [specification](https://github.com/AXS-Protocol/axs/blob/main/spec/AXS-1.md); where a page and the specification differ, the specification is right.

| Page | For |
|---|---|
| [Start](Start.md) | Install, create a commons, the first exchange |
| [Concepts](Concepts.md) | Commons, participants, records, kinds, labels, artifacts, signals, the journal |
| [Integrations](Integrations.md) | The Claude Code plugin and the Codex integration |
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

Status: beta. Version 0.5.1 implements the draft of AXS 1, on the way to 1.0.0. A change to the store's form raises the store's version ([ADR 0010](https://github.com/AXS-Protocol/axs/blob/main/docs/adr/0010-admission-cues-rows-kept-beside-the-journal-and-a-store-s-version.md)); from 1.0.0 on, a breaking change to the command line or to a reply needs a new major version. One machine, one operating-system user, Python 3.11 or later on a POSIX system.
