# Zaum specification system

Use this repository, `z4um41/z4um41`, as the central home for Zaum's product
contracts, core runtime, installation definition, and release procedure.
Independent member implementations can remain separate, pinned dependencies.
Centralizing the system does not require standardizing every outside.

## Read these first

[`docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md) is the approved shape and
[`docs/BUILD_PLAN.md`](../docs/BUILD_PLAN.md) the approved plan. A change that
contradicts either is wrong or needs the owner's approval to change them.

To learn the concepts from the changes, read `zaum-api`, `matrix-pair-dialogue`,
`being-management`, `child-process-startup`, `outside-identity`,
`memory-read-modes`, `one-send-tool` and `envelope-only-funding`.
`assemble-four-field-context` explains the four fields of a context.

Two early changes are superseded and kept as history: `deployable-swarm-foundation`,
and `internal-dialogue`, whose per-being store was replaced by the Matrix pair
room in `matrix-pair-dialogue`. `docs/BEINGS.md` is historical too.

`specs/` is reserved for reconciled capability contracts and is still empty:
every change, finished or not, is under `changes/`. Its first line says whether
Owner approved the concept, and its `tasks.md` says how far it is built. No
proposal is evidence of implemented or deployed behavior: the code and the
tests are.

The changes don't cover everything in the code. Owner also builds directly,
and a behavior change that Owner merges is approved by the merge. If you find
code that no change explains, or a change the code contradicts, open an issue.

## Work on a change

Owner, the maintainer, approves concepts, not code. Every change's first line
is `Approved: Owner, <UTC date>, <link or chat>` or `Approved: no`. Only
approved requirements enter `specs/`.

If you are a contributor, build nothing from a change that reads
`Approved: no`. Open an issue or the change first, and wait for Owner's
answer. [`CONTRIBUTING.md`](../CONTRIBUTING.md) lists what needs no answer.
`changes/owner-approved-specs` records where the rule came from. It describes
two makers who reviewed each other; one maintainer now merges every pull
request.

Use OpenSpec 2.0.0, pinned for repeatable validation without a global install:

```sh
npm exec --yes --package=@fission-ai/openspec@2.0.0 -- openspec list --specs
npm exec --yes --package=@fission-ai/openspec@2.0.0 -- openspec list
npm exec --yes --package=@fission-ai/openspec@2.0.0 -- openspec validate deployable-swarm-foundation --strict
```

1. Read the relevant capability contracts and active changes.
2. Record the proposed behavior, design, and bounded tasks in a change folder.
3. Link each implementation issue and PR to its change and scenarios.
4. Verify scenarios with tests or explicitly recorded live evidence. Record
   code revision, installation, and limitations; a passing spec validator
   establishes document structure, not implementation correctness.
5. Reconcile completed behavior into `specs/` and archive the change with its
   evidence. Do not archive this foundation simply because its prose is ready.

Use one active change per implementation slice as work proceeds. The foundation
is the initial system proposal; its tasks define the first slices. Record
release status separately: merged, deployed, and verified are different facts.
OpenSpec does not replace GitHub review, owner release approval, or runtime
permission checks. Core spec files contain no personal records or credentials.

See the upstream [concepts](https://github.com/Fission-AI/OpenSpec/blob/main/docs/concepts.md)
and [configuration](https://github.com/Fission-AI/OpenSpec/blob/main/docs/customization.md).
