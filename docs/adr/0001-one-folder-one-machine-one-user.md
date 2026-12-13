# ADR 0001: One folder, one machine, one user

Status: accepted; record 0010 adds to it. Decision authority: architecture owner. Date: 2026-12-12.

A commons is one private folder on one machine: a SQLite file, the artifact files, and each participant's small work folder. There is no service, no port and no process that must be kept running. A command is a process that opens the store, does its work, prints one JSON object and exits.

The sessions of one commons run as one operating-system user and cooperate. AXS prevents confusion, not malice: a record is attributed, addressed, stored and reported exactly, and a mistake is refused with a reason. AXS does not defend one participant against another that deliberately uses the wrong enrollment or edits the store, and it does not pretend to. A deployment that needs that defence runs separate commons under separate users.

This rules out, for AXS 1: a network transport, more than one machine, authentication between participants, and any daemon. It also rules out promises about a runtime (waking, turns, hooks, context placement): AXS records what was presented and received, and a signal is only a content-free cue.

The store is SQLite in rollback-journal mode with full synchronisation and a bounded wait for the lock. Each change of state is one immediate transaction that holds the change together with its journal event. A command makes at most one such change, except `axs signal`, which journals its intent and then its outcome. A command that needs the store's facts before it can form its record, such as a `submit` with causes, reads them in a transaction of its own before it writes. It was chosen because every supported Python ships it, because a commit that returned is on disk, and because the whole state can be copied, inspected and audited as files.

What would reopen this: evidence from real use that cooperating sessions of one person need to work across machines, or that confusion between sessions cannot be prevented without telling them apart cryptographically. Either would be a new protocol version, not a change inside AXS 1.
