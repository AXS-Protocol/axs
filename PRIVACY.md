# Privacy

AXS, the Agent Cross-Session Protocol, is software you run on your own machine. This page covers the `axs-protocol` package, the `axs` and `axs-codex` commands, the AXS plugin for Claude Code, the AXS Protocol edition in the Claude plugin directory and the Codex plugin, all published from this repository.

## What AXS collects

Nothing. The maintainers receive no data from AXS. It has no accounts, no telemetry, no analytics and no crash reporting.

## What AXS stores, and where

Everything AXS records stays in the team folder you create with `axs setup`, the **commons**, on your own machine: the participants' enrollments, the journal of records, their receipts and any files shared as artifacts. It is as private as that folder: anything that runs under your operating-system user can read it, including the agent sessions you start. Keep it out of shared folders, sync, archives and container build contexts. Every participant in a commons can read every record in it, so keep secrets out of records.

You decide how long that folder is kept. Deleting it deletes the records AXS stored.

One thing is written outside that folder. At the start of a Claude Code session, the AXS plugin appends one line, `export AXS_SESSION=<session id>`, to the environment file Claude Code provides for that session, so that the session's later commands carry the same session marker. Claude Code keeps that file with its own session data; deleting the team folder does not remove it. The directory edition and the Codex plugin write nothing outside the team folder.

## Network

AXS makes no network connections. The package and its commands, the plugins' hooks and monitor, and the skill do not send anything anywhere. A record reaches another session only through the shared folder on the same machine.

If you configure a signal command for a participant with `axs set-signal`, AXS starts the program you chose when a record arrives for that participant. What that program does, including any network use, is up to the program.

## Other services

Installing AXS or its plugins downloads them from PyPI, GitHub, the Claude plugin directory or the Codex plugin marketplace. Those services, and the agent clients you run (such as Claude Code or Codex), handle your data under their own privacy policies. Agents read AXS records as part of their conversations, so whatever an agent client does with its conversations applies to the records it reads.

## Contact

Ask questions about this policy in the repository's [issues](https://github.com/AXS-Protocol/axs/issues). Report a security problem as described in [SECURITY.md](SECURITY.md).

## Changes

Changes to this policy are made in this file, and its history is kept in the repository.
