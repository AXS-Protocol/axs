# ADR 0007: Knowledge lives in contracts, checks and tests, not in comments

Status: accepted. Decision authority: architecture owner. Date: 2026-12-12.

Code comments are kept to the minimum. A comment is written only for an invariant that the code cannot show and that no check can hold. What a function promises is its typed signature and one docstring line that states the contract. Why a road was taken is a decision record. What must stay true is a linter rule, a row of the guarantee judge, a planted defect or a test.

A comment is the one place where knowledge about the code can go false without anything failing. A type is checked by the type checker in every hosted run (not while a command runs), a test fails, a linter rule reports, a planted defect is caught or missed; a comment that no longer matches the code is still there, still read and still believed. So anything worth knowing about the code is moved to a place that fails when it stops being true.

The contract of the package is therefore: the typed signatures and value types of each module, under strict type checking; `spec/vocabulary.json` for every name; and the tables of the specification. A reader who wants the reasons reads the specification, the design page and these records, not the margins of the source.

The rule has a budget, which the linter (record 0005, layer 7) is to hold from the day its job runs, and which review holds until then: per source file of the package and of the tools, at most three comment-only lines or three per cent of the code lines, and no commented-out code. Tests are not budgeted, but the same sentence applies to them. A comment that restates the code, tells its history or explains what a name already says is removed; where a removed comment held something true and non-obvious, it becomes a check or a sentence of the design page.

This rules out: narrated code, a multi-line docstring that explains an algorithm, a change log in a file, a "note to self", and disabled code kept as a comment. It does not touch the comment that pins a workflow action's tag beside its commit.
