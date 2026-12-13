<!-- Thank you for contributing to AXS. Write each paragraph or bullet on one line: GitHub shows a single newline as a line break. Delete any section that does not apply, except Summary, Testing and Checklist. -->

## Summary

<!-- What this pull request changes and why, in two to four sentences. Link the issue it resolves, for example "Closes #<issue number>". -->

## Kind of change

- [ ] Protocol behaviour (the specification changes)
- [ ] Implementation of specified behaviour (no protocol change)
- [ ] Integration (plugins, skill, hooks)
- [ ] Documentation only
- [ ] Tooling, CI or packaging

## Specification

<!-- The sections of spec/AXS-1.md this change follows or changes, and the guarantees it touches. Write "none" with a reason if it touches none. -->

## Design record

<!-- The design decision record this change rests on, a new record added in this pull request, or "none needed". -->

## Compatibility

<!-- Does this change the command line, a reply field, the record form or the store format? If so, say what changes for an existing user or commons and how to upgrade. Before 1.0.0 such changes are allowed, and each one is listed in the release notes. -->

## Testing

<!-- The scenarios and unit tests added or changed. For a new check: the defect you introduced on purpose to see it fail, and the test that failed. Say what you could not test. -->

## Release note

<!-- One line for the CHANGELOG, written for users, or "none" for an internal change. -->

## Checklist

- [ ] A change to the protocol changes the specification first; work that implements what the specification already says needs no change to it. Every change of behaviour has a scenario, and the code has unit tests.
- [ ] The checks in CONTRIBUTING.md pass locally.
- [ ] No inline suppression: findings are fixed in the code.
- [ ] Each commit is focused, its message reads `area: what and why`, and it carries no trailer (no co-author, sign-off or generated-by line).
- [ ] The branch is up to date with `main` and has no merge commits.
- [ ] User-facing documentation is updated where users see the change.
