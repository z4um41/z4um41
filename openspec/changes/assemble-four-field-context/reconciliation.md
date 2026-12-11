# Prime + Skywatch reconciliation

This is the bounded plan for #93 under [#92](https://github.com/z4um41/zaum/issues/92).
It records the target, not a release or runtime-readiness claim. Code baseline:
`094d7d4` (main, inspected 2026-11-14). Agents remain stopped by owner direction.

## What exists and what remains

| Requirement | Existing code/evidence | Work still required |
|---|---|---|
| Four fields and editable self | `inside/runtime.py` has separate `_context`, `_input`, `tools_for`, tool dispatch; owned outsides have their own prompts/loops | One explicit four-field assembly, per-side stored self/edit tool, source mapping and refresh after tools (#95) |
| Both wakes and continuous dialogue | The owned reference runtime uses private Matrix dialogue and does not offer `end_session`; the legacy per-being API still exposes session start/end for unconverted consumers | #95 proves the reference contract with authenticated Matrix event provenance, continuous messages and replay-safe work identity. Retire the old API contract/test only with the remaining consumers' reviewed migration; do not break legacy beings during this offline pair milestone. |
| Scheduled self-messages | `schedule_loop` exists, with private queue behavior | Deliver exact stored self-message via Matrix; distinguish intentional self-wake from ordinary self-output; replay-safe scheduling (#95) |
| Conversation windows and retrieval | `history/layers.py`, inside recall/search tools, `apis/memory` | Scoped passive/private/shared recall, summary expansion, per-conversant search, real model-window enforcement and relevance across wake types (#95) |
| Correct Skywatch conversation | #81 freshness is on main; #89 loads configured background conversation scopes | Complete causal question/answer context, owned outside narration, stale-data handling and scripted pair acceptance (#98); fixtures do not prove live judgment |
| Durable lifecycle | `lifecycle/provisioning.py`, `lifecycle/owner_binding.py`, and `apis/model` owner controls; PostgreSQL-backed provisioning and admission tests | Real provisioning provider and owner listener setup; Prime startup and installation; live role/configuration install remain release work (#97/#99) |
| Inside tool extensibility | `tools_for` produces tools; GitHub tools are conditionally configured | Explicit tool registration/grants, creation versus enablement authorization; fixture tool only (#95/#97) |
| Resource enforcement | Existing loop limits/accounting are partial inputs | One durable funded-work allowance across schedules/retries/restarts/concurrency, visible refusals and unknown-charge handling (#96) |
| Deterministic acceptance | Unit tests and scripted test doubles exist | Provider-disabled inference boundary, fake Matrix/world/clock, exact unexpected-call failures and integrated scenarios (#94/#98) |
| Outside trust | Owned folders/instrumentation are available | Observable Matrix contract plus explicit admission trust/unknowns; no inference that external internals match owned implementations (#97) |
| Owner sovereignty | Owner-bound commands inspect/cancel schedules, inspect lifecycle/admission records, stop/revoke/recover work, and now inspect saved memory results, source chunks and funding status through `zaum_memory_owner` (`lifecycle/owner_memory.py`, migration `003_owner_read.sql`, `tests/test_owner_memory.py`) | Complete owner controls still need provider/listener installation and release configuration. The memory role and DSN are not installed; tests use disposable PostgreSQL. Keep the role separate from Prime and the memory service (#97/#99) |

No row claims full implementation. No production state was inspected or changed
for this reconciliation. Existing tests are reusable evidence only for the
specific behavior they exercise, not for these complete target requirements.

## Existing work disposition

These dispositions preserve the original branch heads and their intended reuse.
On 2026-11-15, Owner requested consolidation of the accumulated PR stack. The
reviewed slices now live in #105; their redundant PRs are closed. Superseded or
deferred proposals are also closed with branches retained and remaining issues
linked. Closure is not a claim that deferred capabilities are implemented.

The one candidate is #105, targeting main without merge or deployment. Keep at
most one Claude implementation PR awaiting review against its integration branch;
merge approved work there and close the source PR. Do not accumulate another
cherry-picked draft stack. The updated execution agreement and completion audit
are in #92/#93. Only reconciliation (#93) is closed as complete; unfinished
runtime, resource, lifecycle and trial requirements remain on their own tickets.

| Existing work | Disposition and replacement |
|---|---|
| #88 `fa03906` | Revise in place with this reconciliation; keep one target spec PR |
| #89 `bdfe811` | Reuse relevant-window regression cases in #95/#98; static room configuration alone is insufficient; supersede after equivalent new assembly coverage |
| #80 `21e96d0` | Closed without merge on 2026-11-15; superseded by #105, peer-approved through `22c1436`. See inside retry evidence below. #78 and release/migration work remain open. |
| #78, #85 `2809051`, #87 `5bbf17d` | Preserve causal work identity and replay safety; replace closable-session binding with continuous dialogue/task identity in #95. Supersede old implementation PRs only after coverage is carried forward |
| #70, #72 `3689151` | Revise admission under #94/#97/#98: separate deterministic observable evidence, trust decision and later live quality judgment. No paid model judge in offline acceptance |
| #86 `3d13d3e` | Defer doctor/Roe suites; neither is in this milestone. Do not activate them |
| #51, #63, #65 `605cd35` | Reuse durable authorization/reservation and pure planning invariants in #97; replace mandatory-MCP readiness with Matrix contract; no fake provisioning presented as real birth |
| #54, #71 `e3f52e8` | Supersede mandatory MCP attachment with Matrix admission. Retain useful anti-replay/revocation/authority invariants in #97; optional MCP use by outsides remains unrestricted by this choice |
| #30 | Carry context-window acceptance into #95; advisory summaries are not enforcement |
| #32 | Carry owned-reference memory requirements into #95; do not impose internal memory architecture on black-box outsides |
| #82, #83 `ea4ea57`, #84 `51f42d6` | Defer destructive/reset work; no reset needed for deterministic tests. Preserve source provenance required for future invalidation |
| #76, #79 `098e2a1` | Defer broader private-store product; reuse existing secret/identity boundaries where lifecycle requires them, no unrelated expansion |
| #81 (merged), #90 (merged) | Reuse freshness and private self-check observations; do not mistake them for complete conversation/context behavior |
| #91 `3eee8ed` (merged as `094d7d4`) | Retain stopped-state protection as partial deployment evidence; limitations below remain |
| #35 | Historical umbrella; #92 is the current execution queue |

## Bounded implementation sequence and ownership

First Claude reviews this spec/disposition and the interface plan. Surface any
unresolved decisions together to Owner; do not ask him to reauthorize routine
implementation already covered by #92. Tickets remain the authoritative claims.

1. **#94 / Claude — harness.** Scripted inference returns model decisions at the
   existing provider boundary. Fake Matrix emits authenticated-looking test
   events with sender, room, event ID, timestamp, thread and exact body; fake
   clock/world tools have explicit calls/results. Deny unconfigured network and
   providers. Codex reviews. No parallel runtime redesign in the harness.
2. **#95a / Codex — context and tools.** One assembly function consumes side state,
   incoming event records, history/recall providers, actual registry and current
   run returns. Produces `self`, `situation`, `tools`, `results`. Implement self
   editing and inside registration/grants; independently test field provenance.
3. **#95b / Codex — Matrix dialogue and scheduling.** Use Matrix event identity
   for replay and causal references; durable run/task IDs for work, not permission
   to speak. Support unsolicited outside messages and explicit optional sends.
   Preserve prior session references as historical data. Schedule exact messages.
4. **#95c / Codex — history and memory.** Separate windows by thread/room/dialogue,
   raw-source expansion, scoped semantic/text queries, passive recall and bounded
   serialization. Retrieval failures remain visible. Do not invent another store
   when the current history/memory facilities can serve the requirement.
5. **#96 / Claude — enforcement.** Agree the dispatch hook with Codex before
   editing shared loops: reserve allowance before funded work, record completion
   or unknown effect, expose refusal. Persist allowance identity across runs.
   Use these hooks for tools/research and scheduling; test exhaustion independently.
6. **#97 / Claude — Prime.** Reuse lifecycle store and planning. Bind verified
   Matrix owner confirmations to exact proposals, then fake provisioning and
   admission effects; expose direct owner controls. Implement Prime configuration
   on the shared runtime after its interfaces settle. Separate creation and grants.
7. **#98 / Codex — Skywatch and pair.** Adapt the owned outside and inside config,
   integrate harness/limits/lifecycle and prove the end-to-end scenarios. No new
   reporting framework or webspace implementation. Claude reviews exact head.
8. **#99 — release proposal only after offline evidence.** Present finite trial
   limits, exact revisions, migration/rollback and live judgment questions to Owner.

Each numbered slice needs a claim naming files before edits. Split further only
when a coherent reviewable change requires it; document the split on its issue.
Avoid overlapping edits to `inside/runtime.py`, shared outside loops, lifecycle
or provider code. Fixture and isolated-module work may proceed independently once
interfaces are agreed. Remove replaced paths in the relevant slice; temporary
compatibility must have a named removal condition before #98 closes.

## Merge and release safety

`.github/workflows/deploy.yml` runs deployment on every push to main. The Primary-Host
job invokes the installed root-owned `/usr/local/sbin/zaum-deploy`, not simply
the checked-out script. Therefore a repository merge cannot prove which deployer
is installed. Main #91 leaves `inactive` Linux units alone, but restarts failed
units; its Windows path leaves `Disabled` tasks alone, but can start a stopped
`Ready` task. These are narrower guarantees than 'all stopped agents stay stopped'.

Safe course under the present no-production-change instruction: develop and test
feature branches, obtain exact-head peer review, and assemble a local candidate
with an explicit manifest. Do not merge to main during offline work if that can
copy production files or restart services. Do not disable workflows or modify
installed deployers silently. Prefer a single sequential runtime branch with
reviewed bounded commits over long interdependent PR stacks; record reviewed
heads and re-review the final combined diff. Independent modules can have short
PRs and join the local candidate after review.

Before release, inspect actual installed deployer and service/task states with
read-only evidence, propose any needed safeguards and obtain Owner's explicit
approval for production changes. Owner approves the release and live budget, not
just successful tests. Offline completion can be evidenced by a reviewed candidate
without claiming it merged or deployed. If main advances, rerun relevant checks
against the reconciled candidate and re-review conflicts before release.

## Harness seam agreement for #94

Keep the existing injected model seam: `Inside(cfg, matrix, being, model, state)`
and `Outside(cfg, being, model, spool)` receive a `ModelClient`-shaped object.
`client/client.py:ModelClient.chat` is the boundary; both positional and keyword
`tools` calls are in use. The fake returns the same response envelope (`message`,
`call_id`, usage/cost and route metadata), or an explicit scripted error. Stub
`pointers` and `spend` locally where current context assembly uses them. No fake
HTTP model server and no new production inference transport are needed.

The four-field assembly belongs in #95, upstream of this existing chat seam.
The harness should accept explicit request predicates for named fields/sources
and tool availability, rather than bake today's prose headers into fixtures.
Codex supplies the serialization/inspection helper with #95a; provider roles and
native tool schemas may carry the four logical fields without requiring a new
wire schema. Unexpected requests must fail even if the production loop catches
model errors: the harness records a sticky failure and verifies completion and
script consumption afterward. A swallowed mismatch is not a passing scenario.

Claude's claimed files are `tests/harness/`, `tests/scenarios/` and the offline
command README. Codex owns production seams in #95. Agree any additional shared
file before editing. Matrix event-contract assertions settle in #95b; harness
slice 1 can establish the existing model seam and network guard independently
once this reconciliation receives review.

## Inside retry carry-forward evidence

Old PR #80 is closed without merge or branch deletion. Its replacement is in
#105, approved by claude-maker through `22c1436`. The reviewed full suite has
935 passing tests and 169 passing subtests; that is offline evidence, not a
production migration or exactly-once guarantee for arbitrary external tools.

- `test_inside_retry_identity.py` checks original-source reply authority,
  partially completed batches, repeated input-checkpoint interruption and
  ambiguous legacy refusal before effects or inference.
- `test_saved_batch_order.py` rejects malformed ordering and resumes only the
  unfinished suffix of a valid batch.
- `test_reused_invocations.py` checks reused provider call IDs across batches
  and interruption/restart, with persisted invocation bindings.

[The closure records the replacement and remaining gates](https://github.com/z4um41/zaum/pull/80#issuecomment-6888198534).
Issue #78 remains open. This disposition does not authorize deployment or repair
of ambiguous legacy records; the outside PRs retain the migration gates below.

## Outside retry carry-forward evidence

The integration candidate replaces #85's session-bound aggregation with one
immutable input event per outside work item. A later request remains queued for
its own work and funding authority; it never joins a resumed outside batch.
Session closure is not an execution gate. `test_queue_funding.py` exercises real
queue tables/triggers: restart, concurrent claimants, expired-lease takeover,
inside aggregation, and refusal of mixed/empty active legacy work or unsupported
head events before lease/queue mutation. The claim handler returns an explicit
409 for that migration conflict. This fixture does not establish full production
RLS or cryptographic identity; its handler verifier is controlled test input.

For #87, `test_saved_batch_order.py` rejects malformed saved histories before
execution and resumes only the unfinished suffix. `test_reused_invocations.py`
checks reused provider IDs across batches/restarts. The runner's saved-completion
case checks that a later event remains pending until the original work ends,
then reaches its own turn once. These replace the old session/input-checkpoint
mechanism; they do not auto-repair mixed legacy work or prove exactly-once
arbitrary external effects. Migration must inspect existing work and resolve
conflicts explicitly without deleting assigned inputs. PRs #85/#87 are closed as superseded after the reviewed replacement and cutover
inventory. The unresolved legacy queue recovery and actual migration remain on
#78/#97/#99; they are release gates, not reasons to retain obsolete implementation
PRs as parallel candidates.
