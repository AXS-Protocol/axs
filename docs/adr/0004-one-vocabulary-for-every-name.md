# ADR 0004: One vocabulary for every name

Status: accepted. Decision authority: architecture owner. Date: 2026-12-12.

Every kind, state, limit, refusal code, failure code, event type, signal outcome and exit status is a member of one file, `spec/vocabulary.json`, which belongs to the specification. The package ships a byte copy and reads its names from it. The sets are closed: a name that is not in the file does not exist in AXS 1.

A name is added, changed or removed in the specification first, with the sentence that gives it meaning; then in the vocabulary; then in the code and its tests. Checks hold the chain together, each with a stated reach. The packaged copy is compared with the specification's file byte for byte, and the specification's lists of codes, event types, kinds and exit statuses are compared with the vocabulary. No module but the one that loads the vocabulary spells a refusal code, a failure code, an event type or a kind itself, and an ending built with a code outside the vocabulary raises an error instead of being printed. That test does not cover the record states, the answer states or the signal outcomes. A name invented in the code and used only as free text is not caught by these tests either; both are the linter's work (record 0005). Every refusal code must appear in the text of a scenario, which is a check of the text; that a scenario really provokes the code is checked where the scenario asserts it. Every failure code that can be produced from outside is to be produced by a row of the guarantee judge, from the day the judge's job runs.

Names say what a thing is in plain words. The protocol speaks of a commons, a participant, a record, an exchange, a worklist and a signal; it does not borrow the words of mail, of chat or of any one agent product, and a participant's name is a role, not a product.

This rules out: a status or code invented in the code "for now", a synonym in a document, and a refusal whose reason is only free text. It costs a small ceremony for every new name, which is the intent: names are the protocol's surface, and they are hard to take back.
