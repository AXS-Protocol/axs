# Changelog

Each release implements part of the [AXS 1 draft](spec/AXS-1.md) and names the sections it implements. Before 1.0.0 a minor release may change the command line, the replies or the store; each such change is listed here.

## 0.2.0

- `axs worklist`, `axs receive` and `axs pending`, with the presented and received states (sections 5 and 6.1).
- Drafts kept until their admission is known: `axs drafts`, `axs resubmit` and `axs discard`, which removes a kept draft without sending it; `--to @all`, which addresses every other participant with fewer than 256 unreceived records and must come to 1 to 16 recipients; and `--body-file`, which reads the body from a file in the author's outgoing folder.
- `axs submit` makes the record's id when `--id` is not given.
- At most 256 unreceived records per recipient (section 12).
- Not kept yet: only a submit that creates and admits a fresh `@all` draft names any skipped participants, in `skipped`. Neither recovery of a kept draft nor a duplicate reports them. Nothing else records them; a participant who was left out catches up with `read --since 0 --all`, or from a position saved from an earlier `--all` read known to precede the gap, following `next` with `--all` while `more` is true. When a submit's admission is unknown, the author uses `resubmit ID` for a kept draft; if no draft remains, `read ID` checks for an admitted record. On exit 74, the author runs `drafts` first; submitting with a new ID could create a second record. A refusal at admission, such as `capacity_exhausted`, normally removes the draft. Each of these commands runs through the participant's own wrapper, `bin/<name>`.
- Not in this release: the `release` kind, which is refused `invalid_record`; artifacts; signals.

## 0.1.0

The first release. It implements, from the draft:

- the commons, its names and enrollment (section 3);
- the record, its canonical bytes and fingerprint, and the kinds `request`, `question`, `result`, `finding`, `correction` and `note` (section 4);
- `axs init` and `axs enroll` (section 6.2); `axs submit`, which takes its body from `--body` or `--body-stdin` and its recipients by name; and `axs whoami` and `axs read`, `read --body` included (section 6.1);
- how a command ends, and the limits these commands meet (sections 10 and 12), except the limit on unreceived records, which arrives in 0.2.0.

`axs submit` takes `--id` in this release. A submit that repeats an id with the same bytes returns the first admission; with other bytes it is refused. `axs init` makes a store of version 1, the form before the draft's (section 9).
