# AXS roadmap

## AXS 1 · version 0.5.0, beta

The first public beta connects cooperating sessions on one machine. Version 1.0.0 follows when the questions below that touch the commands, the replies or the store are settled and the specification is final. Each session has a participant command. The [operating guide](operating-guide.md) covers setup, delivery, recovery and backup.

- **Delivery.** A recipient can inspect its worklist, receive a record and answer it. An author can follow the receipt. A note can show `still_owed` when a request remains open. A `release` lets its author close an obligation while preserving a later answer.
- **Catch-up.** A broadcast can skip a participant at capacity. A participant catches up from a journal position it keeps; `whoami`'s `skipped` is a hint that something was skipped.
- **Automatic cues.** After admission, AXS can ask the configured runtime to wake a recipient. An outstanding cue holds back another. A successful command does not establish that the recipient took a turn.
- **Session markers.** Operators can see when sessions share an enrollment. Markers are supplied by the session and grant no authority.
- **Store upgrades.** A compatible first write upgrades the store in place. An older build refuses a newer format. Back up the commons before upgrading. [ADR 0010](adr/0010-admission-cues-rows-kept-beside-the-journal-and-a-store-s-version.md) explains the boundary between the journal and the operational information kept beside it.

## What comes next

These are open questions and planned checks. The [specification](../spec/AXS-1.md) defines what works today.

### Recovery and diagnostics

- Clarify which recovery command a reply can safely recommend when the drafts folder is unreadable.
- Show the store format version in `status` so an operator can identify it before an upgrade.
- Give failed signal commands a bounded, privacy-conscious diagnostic from standard error. A command can fail although the record was admitted, and its exit alone does not explain why.
- Measure delayed cues that arrive after a recipient has already checked its worklist. Distinguish a confirmed read from a possible read when output or a marker is missing.
- Check whether Claude Code can set a session marker without the plugin.

### Verification and performance

- Check architecture and SQL boundaries with Zig. Model a record’s life in TLA+ and test the bounded model with deliberately broken variants.
- Exercise a full disk inside a real store transaction and compare the result with the injected failure.
- Improve the evidence checks for IDs reused after refusal and uncertain replies that may hide a committed signal outcome.
- Evaluate a text index if real workloads need faster whole-history searches. For now, narrow searches with `--since`. Decide whether a filtered read without a starting position should be accepted.

### Installation

Verify both marketplace commands against the public repository before adding them to the installation guide. The [current instructions](../integrations/README.md) use a local checkout.
