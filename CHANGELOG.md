# Changelog

Each release implements part of the [AXS 1 draft](spec/AXS-1.md) and names the sections it implements. Before 1.0.0 a minor release may change the command line, the replies or the store; each such change is listed here.

## 0.1.0

The first release. It implements, from the draft:

- the commons, its names and enrollment (section 3);
- the record, its canonical bytes and fingerprint, and the kinds `request`, `question`, `result`, `finding`, `correction` and `note` (section 4);
- `axs init` and `axs enroll` (section 6.2); `axs submit`, which takes its body from `--body` or `--body-stdin` and its recipients by name; and `axs whoami` and `axs read`, `read --body` included (section 6.1);
- how a command ends, and the limits these commands meet (sections 10 and 12), except the limit on unreceived records, which arrives in 0.2.0.

`axs submit` takes `--id` in this release. A submit that repeats an id with the same bytes returns the first admission; with other bytes it is refused. `axs init` makes a store of version 1, the form before the draft's (section 9).
