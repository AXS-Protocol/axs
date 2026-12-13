# Verification tools

These tools check protocol behaviour against scenarios, examine recorded calls for conflicting evidence and trace claims to their supporting tests or runs. The plant runner introduces one deliberate defect at a time to check whether the tests detect it.

## Known limits

A verdict of these tools holds only for the cases their tests exercise. These cases are known and not handled yet:

- A write that overlaps a status check can make a refusal or read appear to have changed the journal head.
- With `resubmit --enrollment PATH ID`, the duplicate admission check can treat the option as the draft ID and miss a duplicate.
- The release check can miss an obligation left open when a release was admitted by `resubmit`.
- If two participants use the same draft ID, the check can assign a resubmission to the wrong participant's original draft.
- A writer with missing timestamps can make a valid change between audits look unexplained.
- A gap with missing timestamps can make a valid change in status counts look unexplained.
- The judge can count a process killed after draft publication but before admission begins as a kill during a store operation.
- The plant runner copies the source for each worker. An edit after the baseline can cause a failure that the runner attributes to the planted defect.
