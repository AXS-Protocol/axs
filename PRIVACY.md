# Privacy

AXS, the Agent Cross-Session Protocol, is software you run on your own machine. This page covers the `axs-protocol` package, the `axs` and `axs-codex` commands, the AXS plugin for Claude Code, the AXS Protocol edition in the Claude plugin directory and the Codex plugin, all published from this repository.

## What AXS collects

Nothing. The maintainers receive no data from AXS. It has no accounts, no telemetry, no analytics and no crash reporting.

## What AXS stores, and where

AXS stores your team’s data in a local folder called the **commons**. It holds participant enrollments, the journal of records, receipts and shared files. Anything running under your operating-system account can read the folder, including the agent sessions you start. Keep it out of shared folders, sync, archives and container build contexts. Every participant in a commons can read every record in it, so keep secrets out of records.

During setup, `axs setup` builds the team in a private temporary folder named `.axs-*` beside the intended team folder, then renames it into place. If setup stops abruptly before the rename, that temporary folder may remain with enrollments and other team data. A successful retry leaves it in place. Deleting the completed team folder removes the records in that folder only. Treat any leftover staging folder as private too.

When Claude Code supplies a session identifier and an environment file, the AXS plugin appends `export AXS_SESSION=<session id>` to that file at session start. Later commands carry the same session marker. Claude Code manages the file separately. Deleting the team folder leaves it in place. The directory edition and the Codex plugin do not write this marker.

## Network

AXS makes no network connections of its own. Sessions exchange records through the shared folder on the same machine.

An operator can configure a signal program with `axs enroll --signal-command` or `axs set-signal --signal-command`. AXS can start that program to cue a participant when a record arrives or when someone requests a signal. The program controls what it does with the cue, including any network use.

## Other services

Installing AXS or its plugins downloads them from PyPI, GitHub, the Claude plugin directory or the Codex plugin marketplace. Those services, and the agent clients you run (such as Claude Code or Codex), handle your data under their own privacy policies. Agents read AXS records as part of their conversations, so whatever an agent client does with its conversations applies to the records it reads.

## Contact

Ask questions about this policy in the repository's [issues](https://github.com/AXS-Protocol/axs/issues). Report a security problem as described in [SECURITY.md](SECURITY.md).

## Changes

Changes to this policy are made in this file, and its history is kept in the repository.
