# Architecture decision records

A decision that shapes AXS, and that a later change could undo without noticing, is written here once: what was decided, why, what it rules out, and what would reopen it. The specification says what AXS does; the [design](../design.md) says how the reference implementation is built; a record here says why a road was taken and another was not.

## How they are used

- **Before a change of behaviour or structure**, read the records that touch it. A change that goes against an accepted record is not a code change: it starts with a new record that supersedes the old one, and that record is accepted before the code is.
- **A pull request names the record it rests on**, or says that none is needed. A change that makes a new decision of this kind brings its record in the same pull request.
- **A record is short**: a title, one status line, then three to five paragraphs of decision and consequence in plain words. No template sections. It states what was decided, not the history of the discussion.
- **A record is never rewritten.** When a decision changes, a new record says so and names the one it supersedes; the old one gets a status line that points forward and is otherwise left as it was. Numbers are never reused.
- **Status** is one of: proposed, accepted, superseded by NNNN, withdrawn. The decision authority is the architecture owner; the project's owner has the last word.

## The records

| # | Decision | Status |
|---|---|---|
| [0001](0001-one-folder-one-machine-one-user.md) | One folder, one machine, one user: a commons is a private folder with no service | accepted; added to by 0010 |
| [0002](0002-immutable-records-one-journal-a-separate-audit.md) | Immutable records, one journal, and an audit that replays it with its own code | accepted; added to by 0010 |
| [0003](0003-standard-library-only-and-the-command-line-is-the-interface.md) | Standard library only, and the command line is the interface | accepted; one exception in 0009 |
| [0004](0004-one-vocabulary-for-every-name.md) | One vocabulary for every name | accepted |
| [0005](0005-verification-in-layers-each-with-a-planted-defect.md) | Verification in layers, each of which must reject a planted defect | accepted |
| [0006](0006-how-a-change-reaches-main.md) | How a change reaches the main branch | superseded by 0008 |
| [0007](0007-knowledge-lives-in-contracts-checks-and-tests-not-in-comments.md) | Knowledge lives in contracts, checks and tests, not in comments | accepted |
| [0008](0008-a-change-set-is-proven-in-a-real-run-before-it-reaches-main.md) | A change set is proven in a real run before it reaches the main branch | accepted |
| [0009](0009-a-record-s-body-can-be-read-as-its-exact-bytes.md) | A record's body can be read as its exact bytes | accepted |
| [0010](0010-admission-cues-rows-kept-beside-the-journal-and-a-store-s-version.md) | Admission cues, rows kept beside the journal, and a store's version | accepted |
