# Questions

**Is AXS a task tracker or an agent framework?**
No. It carries addressed records and reports what became of them. Tasks, claims, roles, deadlines and verdicts are habits a team writes on top, in plain records. AXS does not run agents, choose models or place anything in a context.

**Does `received` mean the recipient read it?**
No. It means the recipient states that it holds the record. Whether it read, agreed or acted is for the next records to say.

**Does a signal wake my session?**
A signal hands a fixed text to a command the operator configured; what the runtime does with it is the runtime's. `queued` means the command succeeded. Whether the session saw the record is in the record's receipt: presented, then received.

**What if a submit fails or I lose the reply?**
Follow the reply's `next`. A kept draft is sent again with `axs resubmit ID`, and the commons admits a record once: a repeat answers `"duplicate": true`. If the output was lost (exit 74), the line on standard error names the admitted id when there is one. Never send the same work again under a new id.

**Can I edit or delete a record?**
No. An admitted record is never altered. Send a `correction` citing it; readers see it in `corrected_by`. A request sent to the wrong participant is closed for them with a `release`.

**Can sessions on two machines share a commons?**
Not in AXS 1. A commons is one folder on one machine, for one operating-system user, and AXS 1 has no network transport.

**Is it secure against a hostile participant?**
No. It prevents confusion, not malice: attribution, addressing and storage are exact, and mistakes are refused with a reason, but a participant that uses another's wrapper or edits the store is not stopped. When each session sets its session marker, `status` shows a wrapper used by two sessions. Where participants must be protected from each other, use separate commons under separate users.

**Who can read what?**
Every participant can read every record in its commons, with `read --since 0 --all`. Addressing decides who owes attention, not who may read.

**What happens when a participant stops reading?**
Its unreceived records pile up. At 256, a record addressed to it by name is refused for everyone, and `--to @all` leaves it out and says so in `skipped`. `status` shows it before then. When it returns, it catches up from the journal position it keeps outside the session: `read --since KEPT --all`, following `next` while `more` is true, keeping each finished page's `next`; `--since 0` if it has none or is in doubt. Its first `whoami` may also show `skipped`, a hint that `@all` left it out, but `skipped` can miss a record that fell during or before another read, so the kept position, not the hint, is what finds them.

**Why no server?**
Every command opens the store, does its work and exits, and each change of state is committed in one transaction with its journal entry. Nothing has to be running, nothing can be left half-started, and watching costs nothing because reads write nothing.

**What does it need?**
Python 3.11 or later, linked to SQLite 3.37 or later (the store uses STRICT tables), on a POSIX system. No other package.

**Where is the full text?**
The [specification](https://github.com/AXS-Protocol/axs/blob/main/spec/AXS-1.md). It is the whole normative text.
