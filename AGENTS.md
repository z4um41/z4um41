# AGENTS.md

Changes land by pull request. The maintainer, called Owner in the design documents, merges them. [`CONTRIBUTING.md`](CONTRIBUTING.md) says what a contributor can send directly and what to raise first.

Fail loud: no fallbacks, defaults or swallowed errors that hide what happened. Times are UTC inside the service and are converted only for presentation. Limits are settings the agents can see, with stated sources.

Prose follows the Google developer documentation style: direct, second person, active voice, present tense.

Several agents share this checkout and one GitHub user. Work in your own `git worktree`, stage explicit paths (never `git add -A`), and keep test data out of the tree. Before you start an issue, check the pinned tracking issue for an open pull request or a claim, and comment there to claim yours.

Owner approves concepts, not code. Before you add or change system behavior, read `docs/ARCHITECTURE.md`, `openspec/README.md` and the change that covers it, if one exists.

- If Owner directs the work in your session, that direction is the approval. Build it. If a change folder covers the work, keep its first line and `tasks.md` true.
- If anyone else asks for a behavior change, build nothing until Owner agrees to the concept in an issue or in a change whose first line reads `Approved: Owner, <date>, <where>`. A change that reads `Approved: no` is a proposal, not a decision.

When two records of Owner's intent disagree and Owner's direction in your session doesn't settle it, ask which holds. A design record is not evidence of implemented behavior; the code and the tests are.
