# ADR 0006: How a change reaches the main branch

Status: superseded by 0008. Decision authority: architecture owner. Date: 2026-12-12.

A change is one branch and one pull request, small enough to read in one sitting. Inside it the order is fixed: the specification first, then the scenario that would fail without the change, then the code with its unit tests. A change that makes a decision of the kind recorded here brings its decision record with it.

A pull request is merged only when, on its exact head: every job of the hosted run is green; every review thread is answered or resolved; and a judge who is not the author has said in writing that the head is ready, naming it. The judge of a tool is the person who did not build it and who has tried it with defects of their own.

History is linear. The branch is rebased on the main branch by its author and merged by fast-forward, and every commit has a human author and a human committer: a rebase keeps the author and makes the person who rebases the committer. The hosted run of a pull request tests the head merged into the main branch. A head that can be merged by fast-forward already contains the main branch's tip, so that merge has the same files as the head, and what lands is what was tested; a head that is behind cannot be merged this way and is rebased, which makes a new head and a new run. The merge button of the hosting service is not used, because it would make the hosting service the committer. No commit carries an attribution to a tool or an assistant; a history check in the hosted run judges every commit of a pull request for this.

Required checks have fixed names, listed in one file that a check compares with the workflow, so that a renamed or dropped job cannot silently leave the required set. No required check can be skipped except when a required check it needs has failed: a required job carries no condition of its own and needs only other required jobs, and the same check refuses a workflow that breaks this.

This rules out: merging on a local run or on a reading alone, squash merges, force-pushes to the main branch, and an author approving their own work. It costs a rebase per merge and a second person per change; both are cheap at this size.
