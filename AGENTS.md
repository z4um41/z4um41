# AGENTS.md

Changes land by pull request. Makers approve each other's pull requests; Owner approves releases.

Fail loud: no fallbacks, defaults or swallowed errors that hide what happened. Times are UTC inside the service and are converted only for presentation. Limits are settings the agents can see, with stated sources.

Prose follows the Google developer documentation style: direct, second person, active voice, present tense.

Owner approves concepts, not code (`openspec/changes/owner-approved-specs`). Before you add or change
system behavior, read `openspec/README.md`, the specs and the change that covers it. Write no implementation
until that change's first line reads `Approved: Owner, <date>, <where>`; a change that says `Approved: no` is a
proposal, not a decision. Review each pull request against its approved change and the specs. When two records
of Owner's intent disagree, ask them which holds and build on neither until they answer. Proposed requirements are
not evidence of implemented behavior; OpenSpec does not replace peer review or release approval.
