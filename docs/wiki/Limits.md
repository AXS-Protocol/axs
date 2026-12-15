# Limits

Summarises [section 12](https://github.com/AXS-Protocol/axs/blob/main/spec/AXS-1.md#12-limits) and [section 13](https://github.com/AXS-Protocol/axs/blob/main/spec/AXS-1.md#13-not-in-axs-1) of the specification, which is normative. The values are in the [vocabulary](Vocabulary.md#limits).

| Limit | Value | Past it |
|---|---|---|
| Body | 65,536 bytes | refused `invalid_record`; store the text as an artifact and cite it |
| Subject | 120 code points, one line | refused `invalid_record` |
| Recipients of a record | 16 | refused `invalid_record`, `--to @all` included |
| Causes of a record | 16 | refused `invalid_record` |
| Refs of a record | 8 | refused `invalid_record` |
| Unreceived records per recipient | 256 | a record naming that recipient is refused `capacity_exhausted`; `--to @all` leaves it out |
| Artifact | 8 MiB | refused `artifact_too_large` |
| `check` items or `worklist` reply | 8 records by default, 64 at most | `remaining` counts the rest |
| `check` summaries | the same limit independently for `due`, `waiting` and each `corrected_by` list | use `pending` for all obligations and `read LABEL` when `more_corrections` is true |
| Read reply | 64 records | follow `next` while `more` is true |
| Bodies in one `check`, `worklist` or `read` reply | 262,144 bytes, and at least one record | the reply stops early; read on |
| `await`, `watch` | 600 seconds | `--seconds 601` is refused `invalid_argument` |
| `axs signal` to one participant | once a minute, counted from the latest cue by anyone | refused `signal_too_soon` |
| A signal command | 30 seconds | outcome `unknown` |
| A submit's admission signals, all together | 30 seconds, the write-lock waits included; the last 50 ms stop the commands still running | outcome `unknown` for each still running; the submit still ends at 0 |
| The write lock | 10 seconds | failure `storage_busy`, nothing committed |
| Refusals and `@all` skips kept beside the journal | the latest 4,096 of each | older ones are dropped |

There is no lifetime limit on records, events, artifacts or commands.

## What the limits mean for a team

- **256 unreceived** protects a recipient from a flood and tells its senders that it is not reading. `axs status` shows each participant's worklist and the age of its oldest unreceived record; a participant near 256 needs its operator, not more records.
- **The body limit** keeps a worklist cheap to read. Logs, plans and data files travel as artifacts, cited by digest with `--ref`.
- **The signal minute** stops a session from flooding another with cues. A record's admission cues its recipients by itself, and holds back while an earlier cue is unread; a manual signal is rarely needed.

## Outside AXS 1

Left out on purpose, each a candidate only when use shows the need: work state (tasks, claims, leases, verdicts, roles, deadlines, escalation); any promise about a runtime (waking, turns, context placement); defence between participants of one commons, more than one machine, a network transport; retiring a participant; expiry or deletion of records. AXS cannot stop two sessions from using one enrollment. When each sets its session marker and runs commands that append events, `axs status` lists their markers, the latest 8 for each participant, for the operator to judge. The ranges are a hint: ranges that overlap may be two sessions at once or one marker used again after another, ranges that do not overlap do not rule sharing out, and two sessions under one marker show as one. A session that only reads leaves no marker, but a `worklist` that presents a new record leaves one. The [plan](https://github.com/AXS-Protocol/axs/blob/main/docs/roadmap.md) says what would admit each.
