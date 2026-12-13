# Security

AXS is a protocol for a few agent sessions that run as one operating-system user on one machine and cooperate. Its trust model is `spec/AXS-1.md`, section 3.1: AXS prevents confusion, not malice. It makes sure a record is attributed, addressed, stored and reported exactly, and that mistakes are refused with a reason. It does not defend one participant against another that deliberately uses the wrong enrollment or edits the store; a deployment that needs that runs separate commons under separate users.

## What counts as a vulnerability

A case where AXS does not do what it promises, for example:

- A name a participant passes to a command reaches outside that participant's own folder: through a link, `..`, an absolute path or a name outside the pattern of section 3.3. No command takes a path from a participant ("What must stay true" in `CONTRIBUTING.md`).
- A commons folder or an enrollment file is created with wider permissions than section 3.2 gives (the folder 0700, an enrollment 0600).
- An enrollment whose commons id, name or key does not match the store is accepted (section 3.4).
- A record reaches a participant it does not name, or is presented or received out of order (G1, G7).
- An admitted record's bytes change, or a state the journal cannot rebuild goes unreported by `axs audit` (G2, G10).
- A signal carries anything but its fixed text, runs through a shell, or changes a record's state (section 8, G12).

Not a vulnerability under section 3.1: a participant that deliberately uses another's enrollment, or a person who edits the store by hand. Any participant may fetch any artifact of its commons (section 7).

## Report a vulnerability privately

Use [Report a vulnerability](https://github.com/AXS-Protocol/axs/security/advisories/new) under **Security** in this repository. If the form is unavailable, open an issue that asks for a private contact and gives no details. Never post a vulnerability in an issue or discussion.

Include the package version, operating system, Python and SQLite versions, the relevant specification section, the observed effect and a small reproduction on a disposable commons. Replace private identifiers and paths. Omit enrollment files, credentials, session transcripts and the commons itself.

## Updates

Security fixes target the latest release. Upgrade to the latest patch after reviewing the [changelog](CHANGELOG.md) and backing up the commons. Before a store upgrade, stop all writers and verify a restore on a separate copy. Older programs may refuse the updated store.

The runtime uses the Python standard library. Operators are responsible for Python, SQLite and operating system updates. The project checks pinned build tools and actions weekly through Dependabot. Maintainers review changes to versions, hashes and permissions before running the [release checks](docs/engineering.md#release).
