# Reviews

A review is one page that says what a piece of verification shows and what it does not. One is written for each layer of checks when it reaches the main branch (the workflow, the guarantee judge and its planted defects, the linter, the simulation, the model, the runs with real agent sessions) and one for each release gate. It is written from the author's and the judge's notes, and the judge of the piece confirms it before it is merged.

A review is evidence, not a status page. It is dated, it names the commit it describes, and it is not brought up to date afterwards: when the layer changes enough to matter, a new review is written and the old one stays.

## File name

`NNNN-short-title.md`, numbered in order.

## Form

```markdown
# Review NNNN: Title

Date: YYYY-MM-DD. Commit: the full hash the statements below were checked on. Author of the piece: role. Judge: role.

## What must hold

The rule in one or two sentences, and where it is stated: the section of the specification, the decision record, the line of CONTRIBUTING.

## What checks it

| Check | Where it lives | Runs when | Fails how |
|---|---|---|---|

## What was run

The hosted run (its number and the commit), the matrix it covered, the counts it printed. Local runs are named as local, with the machine's platform and interpreter.

## Planted defects

| Defect | What it changes | Caught by | How it failed |
|---|---|---|---|

A defect counts as caught only when a named check fails (a test's assertion, a judge row's FAIL line, a tool's named finding, the audit's `audit_failed`), with the unplanted commit green on the same check. A defect that only crashes a check (an error before the assertion, a row that did not run), or that no check notices, is listed as missed. A defect whose catch depends on timing is given as "caught in k of N runs", with the runs named, never as caught or missed.

## What this does not show

Every limit known to the author or the judge: platforms and versions not run, inputs not generated, properties left to another layer, and anything a reader might assume from the title that was not exercised.
```

## Rules

- A number in a review comes from a run that is named beside it.
- "Not run" and "missed" are written as plainly as "passed".
- A catch that depends on a race is reported as a rate over named runs; one lucky run is not a catch.
- A review never says a guarantee holds; it says which checks passed on which commit and which planted defects they caught.
