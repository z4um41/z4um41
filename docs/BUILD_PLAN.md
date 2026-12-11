Approved: Owner, 2026-12-04, PR #273 review

# Build plan

One plan, approved once, then built until it works as designed. Owner,
2026-12-04: "i want you to plan the thing out once, i approve, and you
iteratively build till it works as designed".

Approving this plan approves everything in it: the stages, the architecture
sentences in section 4, and the calls in section 5. After approval the two
makers build, review each other, merge and deploy without further approval.
Owner is asked only for the items in section 6, which only he can do.

## 1. What is being built

Owner, 2026-12-05: "the system is just a structure through which to run
realtime data with respect to your provably own historical data." Each slice
is checked against that sentence: it brings in live data, or it keeps the
provable history, or it is structure that can be rebuilt from the other two.

A personal ZAUM installation on primary-host that does the following, end to end,
with no hand steps:

- Prime runs as a pair and births, parents and puts to sleep its children.
- Every being is a pair. Insides share one program and one small tool set.
- Outsides are separate applications that reach ZAUM only through the Zaum
  API. The API holds their credentials, records what they do, and can put
  one to sleep.
- The first sense organs run: mail and the aircraft receiver.
- The person has a record of their authenticated life, an inventory to read
  it, and a public timestamp that fixes it.

## 2. Stages

Each stage is built as small slices that deploy on merge. A stage is done
when its acceptance check has run on primary-host and the output is on the PR.

| # | Stage | Built | Acceptance on primary-host |
|---|---|---|---|
| 1 | Inside tool set | `send_matrix`, `search_memory`, `schedule`, `cancel_schedule`, `update_self`, `read_work_result`; `birth_being` for Prime only. `ask_outside` folds into `send_matrix`. `read_store`, `read_matrix`, `read_summary`, `read_repo` and `recall` are retired. Per-turn send limit as a setting (#269). | A child turn sends twice, hits the limit on the third send, and a turn with no tool call sends nothing. No retired tool is offered to any being. |
| 2 | Context | Per-conversation summary ladder (base 8; spans 8, 16, 24, 40, 64); summaries made once, each pointing to its originals; conversation blocks oldest to newest, waking conversation last; timestamps on every message. Owner quotations out (#267). Fact-only summary request (#268). Profile on first appearance; person search in `search_memory`. Two passive-memory queries per turn. | Prime's context before and after, with token counts. A summary opens to its originals in two steps. A rebuilt context makes zero new summary calls. Prime's six existing summaries are unchanged. |
| 3 | Outsides on the API | An outside declares its credentials; the API stores them and releases one only to the outside that declared it. The API writes a receipt for each release and each reported outside action, as its own user, in a held-history room. Sleep: identity refused, nothing released, nothing carried. A null outside in its own repository, used as the test fixture for all of this. | The null outside is admitted, put to sleep, and admitted again. A release and a refused release each leave a receipt. |
| 4 | First organs | `z4um41/gmail-watcher`: mail in, provider-neutral events inward, authentication mail as entries. zaumai's credentials moved from its environment file into custody. Prime's inward-facing outside in its own repository: birth, sleep, division of funding. | A test mail produces one inward event and one `authentication` entry. zaumai's acceptance passes with no secrets in its environment file. Prime's outside births a child and puts it to sleep. |
| 5 | The person's view | Inventory on the status page: each service, credential and grant, and what was done with each. An inside's context shows its outside's record as facts (#271). | The page lists the Gmail authorization with its uses. A child's context shows its outside's reports, checks, cost, and the turns they started. |
| 6 | Beings reborn | skywatch, modeldoctor and roevweight born again as Prime's children under the one API, each outside in its own repository. Their old per-being services are stopped and kept. | Each being completes a turn started by its own outside. `zaum-e2e-inside-turn` passes. Nothing answers on the old per-being ports. |
| 7 | Witness | A separate single-writer component commits salted hashes of entries and durable state on a fixed tick with every slot filled, and stamps the newest commit through two OpenTimestamps calendars. A standalone verifier with test vectors. Disclosure of one entry. | The verifier, run on another machine with no access to primary-host, confirms a disclosed entry against Bitcoin block headers. A changed byte fails. |

Final check, after stage 7, run from one script: a mail arrives; the watcher
reports it; a child's inside takes a turn and sends; the receipts exist; the
inventory shows them; the next tick commits them; the stamp verifies. Then
primary-host reboots and the same script passes again.

## 3. Not in this plan

- Claims about a person: liveness, registration, uniqueness, same-as-registered.
- Gossip between installations, and proximity records.
- Location entries.
- A vault for the person's own logins beyond what stage 3 stores for outsides.
- Cloud packaging (Terraform, Helm) and the open-source release.

These stay as design in #265 and #270. Nothing in this plan blocks them.

## 4. Architecture sentences this approval adds

Added to `docs/ARCHITECTURE.md` as a section after Identity:

> **Credentials and receipts.** An outside may hold its own credentials for
> the world, or declare them to the API. A declaration names each credential
> the outside needs and what the API does with it: store, refresh, watch for
> expiry. The API keeps declared credentials in its secret store and releases
> one only to the outside that declared it.
>
> The API writes a receipt to the record for every credential release and
> every action an outside takes through it or reports to it: the outside, the
> action, the time, the credential used and the authorization it ran under.
> It writes receipts as a user of its own, in a room only that user and the
> indexer belong to. Receipts belong to the person, who can read all of them.
>
> The API sees the calls an outside makes to it and nothing else the outside
> does. It sets the terms on which it serves an outside. It can put an
> outside to sleep at once: its identity is refused, nothing is released to
> it and none of its messages are carried. An outside that is asleep can be
> woken.

Added to the Components table:

> | Witness | The commit repository: salted hashes of entries and durable state, with their timestamp proofs | Nothing; it reads Matrix and Postgres and calls timestamp calendars |

Changed in "Tools and delegation", to state the settled set:

> An inside's tools are `send_matrix`, `search_memory`, `schedule`,
> `cancel_schedule`, `update_self` and `read_work_result`. Prime also holds
> `birth_being`. Text an inside writes without a tool call goes to its
> notebook, sends nothing and starts nothing.

Changed in Context (`CONTEXT_CASCADE_SPEC.md` reference stays): one sentence
naming the per-conversation ladder as the rule for history.

## 5. Calls this approval makes

Decided by Owner already, recorded here so the plan stands alone:

- One API; outsides are their own applications in their own repositories.
- Custody is optional; the API sets the terms; an outside runs or is asleep.
- An action is available or not; nothing prescribes a grade.
- An entry keeps the third party's signed object where one exists, bound to
  the holder where the installation starts the sign-in.
- A person has one attesting identity, held by their agent; devices are
  sensors.
- No rules, persona or purpose text in any context; the owner appears by
  name and Matrix ID only.

Mine, as recommendations. Approval accepts them; strike any you reject:

1. **The witness is its own component.** This keeps the API stateless, as
   the architecture says, and gives the commit chain one writer.
2. **The person's key is held by the installation** in its secret store.
   Recovery and rotation are not designed here; they belong to the claims
   work in section 3.
3. **A being's memory check returns the installation's verdict.** No compute
   or web tool is granted for it by default.
4. **Tick settings to start:** one tick every 10 minutes, 16 slots, one stamp
   a day. All three are settings.
5. **Old data is kept, not replayed.** skywatch's 3,017 queued events and its
   stuck turn stay in its old database, untouched. The reborn being starts
   from the present. The same holds for modeldoctor and roevweight.
6. **Old services are stopped, not removed.** Per-being APIs and databases
   stay on disk after stage 6.
7. **Origin texts leave contexts.** `ORIGIN_BRIEF.md` files and the `place`
   setting are not shown to reborn beings; the files stay in the repository.
8. **Each OpenSpec change this plan needs** is written by the maker building
   that slice, and carries `Approved: Owner, <date>, build plan PR` as its
   first line. #271 and part 1 of #265 are approved by this plan; parts 2 and
   3 of #265 are not, except the witness as scoped in stage 7.
9. **Inference for building and acceptance:** one envelope of $40 for the
   whole plan, with spend reported per stage. Most acceptance runs use the
   mock model and cost nothing.

## 6. What only Owner can do

Asked once, together, when stage 4 is reached:

- Create or choose the GCP project for the mail watch, and its OAuth consent
  screen and client.
- Sign in to the Gmail account and grant the watcher access.
- Grant the Pub/Sub topic's publisher role to Gmail's push service account.
- Open the $40 envelope, or say a different amount.

## 7. How the work runs after approval

- Codex builds; Claude reviews against this plan and the architecture, and
  verifies on primary-host. Each merges its own PRs after the other approves.
- Before any production database migration: `pg_dump`, SHA-256,
  `pg_restore -l`, as separate commands.
- No fallbacks; a failure stops visibly.
- A decision Owner makes after approval that changes this plan is added to
  section 8 with its date, and built in order. It does not reopen approval.

## 8. Changes after approval

Owner, 2026-12-04, with his approval on #273:

> basically yes, but don't overspecify anything. underspecify. i want to be able to talk to zaumai and have it have, ultimately a min-spec'd onboarding routine, where we wipe all memory systems including matrix. (a full / hard reset / factory settings kind of deal), and where we selectively edit the semantic memories, / graph, and rolodex of other inside agents, raw turns, and summaries (well organized, clear, simple memory system. this is important. could require sophisticated plugins like opensearch, ultimately. rn probably postgres with vectordb is enough

Added to the plan, each stated once and left open in its details:

- **Underspecify.** Every change written for this plan states what it does
  and how it is checked, and no more.
- **Stage 8, after the witness: reset, edit, onboard.**
  - A factory reset by the owner that wipes every memory system, Matrix
    included.
  - Selective editing by the owner of semantic memory, graph, the rolodex of
    other insides, raw turns and summaries.
  - Onboarding by talking to zaumai, with as little specified as will work.
  - Check: after a reset on a test installation, no earlier message, summary
    or memory is reachable by any being, and onboarding by conversation
    brings it back to a working state.
- **Memory stays simple and clear.** Postgres with vectors now, behind the
  interface the architecture already asks for, so a store such as OpenSearch
  can replace it later.

These are owner operations. The architecture says of the interface beings
use that "nothing in it deletes a being or reaches its memory"; that stays
true. Reset and editing are the owner's, not Prime's.

Makers' corrections, 2026-12-04, from Codex's review on #273. They narrow or
order the stages so each can be checked. None adds scope.

- **What part 1 of #265 means here.** Only credential custody, receipts and
  the inventory. Where #265 and this plan differ, this plan holds: one key
  per person held by the installation, and the witness as its own writer.
- **Stage 1 loses no capability.** `search_memory` takes over what the
  retired tools did: fetch one event, literal search, paging by time, and
  opening a summary to what it covers, under the same access checks.
  `search_matrix` is retired with the others. `ask_outside` folds into
  `send_matrix` only after stage 2 shows every joined conversation.
- **Stage 2 keeps the settled rules of #256.** Focus changes display only;
  an unchanged context makes no summary calls; nothing is dropped silently.
  Token counts compare the same input.
- **Stages 4 and 6 include the Prime and zaumai cutover.** zaumai becomes its
  own child being. Prime gets a distinct inward-facing outside, which takes
  over `birth_being`. Prime's own store moves off its per-being API before
  the "nothing answers on the old ports" check.
- **Funding is one envelope.** Owner, 2026-12-04: "a 'being' simply can't be
  run if there's no budget for it. thats all there is to it. prime's
  responsible, and knows both the budget, how much a being under its watch
  spends, how fast, and can shut it off or adjust its cadence or models".
  So Prime sees the budget and each being's spend and rate, and acts by
  putting a being to sleep or changing its cadence or models. Nothing meters
  a share to a being or an outside. The architecture's clause "no being
  spends more than Prime gives it" is removed with the section 4 edits. The
  $40 is that installation envelope, opened before the first paid acceptance
  run.
- **Sleep is tested at its real boundary.** The API stops serving; it cannot
  stop a process or recall a credential already released. Checks: an
  identity token issued before sleep, an open request across sleep, one
  outside asking for another's credential, and a crash between release and
  receipt. A credential's value never appears in a receipt.
- **Stage 5 counts honestly.** Checks in a quiet window are shown only if the
  outside reported them; otherwise the context says unknown. A turn that
  took several reports is counted once. An inside sees only its own
  outside's receipts.
- **Stage 4's mail check** uses a real authentication notice, and asserts one
  inward event across redelivery and restart.
- **Stage 7's check waits.** A stamp is pending until Bitcoin confirms it.
  The final script resumes the same test until confirmed, with a visible
  timeout, and never counts pending as verified. The witness's key, salts
  and commits are backed up from the start.
- **The final check also retries a deploy** at the same commit, and confirms
  that services stopped on purpose stay stopped across a reboot.
- **Stage 8's check** also confirms that old summaries, embeddings and cached
  contexts cannot bring wiped content back. Commit hashes that remain are
  not content. Backups are the owner's and are stated, not erased silently.


Owner, 2026-12-04, in conversation:

> we have in zaum 2 postgres dbs (matrix for 1, zaum for the other) and git, via github.

> we can and should just run both dbs on the same instance for cloud and local deployments

Added to the plan:

- **Two databases on one Postgres instance.** One holds Matrix and one holds
  ZAUM, in cloud and local deployments alike. The witness snapshots both.
- **What that changes.** Tuwunel 1.9.4 stores Matrix in RocksDB and cannot
  use Postgres, so the homeserver becomes one that can (Synapse). ZAUM's
  several databases fold into one.
- **Order.** Owner, same day: "we can archive all data, too, we need no
  accumulated / old datastores (semantic db, etc.)" and "keep em, but
  archive". So nothing is replayed. The new shape starts empty. Every old
  store (Tuwunel's, each old database) is dumped, hashed and kept as an
  archive, then left out of the running installation.
- **Check.** On a test installation first: one Postgres instance lists
  exactly the Matrix and ZAUM databases, and an inside turn passes end to
  end. On the running installation: each archive restores to a listing that
  matches its hash before its source stops.

Owner, 2026-12-05, in conversation. Each is stated once and left open in its
details:

- **Out of the box.** "the most important thing about this system will be
  how great it is out of the box, with no config, how it starts, how you can
  config it purely and fully just through smooth voice", "over the phone,
  not even in front of a computer." One start command that asks nothing;
  the rest is done by talking. A setting the being cannot change itself is
  a defect.
- **First screen.** The beings it ships with, running, shown as a network.
  The face being speaks first. Controls, not words.
- **Spend.** Always visible: the projected bill for the month, the amount
  spent and not yet paid, and last month's bill. Each being's share, now and
  over time. No budget control. Cloud resources carry the tags in
  `infrastructure/billing-tags.json`.
- **Two ways to begin.** Empty, or by importing history that is checked
  against the public hashes recorded at the time. Import joins reset and
  onboarding in stage 8. History that cannot be matched is not imported;
  what services still hold is gathered again by signing in.
- **Stored in many places.** Services hold their own history, archives hold
  the sealed record, the hashes are public, and each installation's setup
  and the code its beings write live in its own git repository. Secrets are
  never in git.
- **Outsides.** A plain outside carries data up or action down and does
  nothing else. Prediction and surprise is one technique among many for the
  outsides that have their own inference; it is required of none.


---

## Milestone 1 Delivery Update (Unified Open Release)

Completed on branch `unified-open-zaum`:
- Core hygiene & `inside-gate` convergence (`api/gate.py`, `inside/gate.py`, `api/db/015_gate_calls.sql`)
- Multi-provider model adapter & pluggable auth (`apis/model/providers.py`, `api/auth.py`, `api/outside_identity.py`, `api/local_identity.py`)
- Outside credential custody, exact-action permission gates, and durable dialogue idempotency (`api/custody.py`, `api/db/016_outside_custody.sql`)
- Held History Witness (`witness/`), Owner Sovereignty controls (`api/owner_ops.py`, `api/db/017_owner_sovereignty.sql`), and First-Screen Owner Console (`api/ui.py`)
- Severable core outsides (`outsides/{common,null,prime,google,imap,face}/`) with Twilio & WebSocket Voice Face
- Turnkey idempotent bootstrap (`scripts/bootstrap.py`), self-contained `compose.yaml`, and OpenSpec proposals (`openspec/changes/unified-open-release/`, `openspec/changes/phone-onboarding/`)

Next milestone (pending post-Milestone-1 plan review): Milestone 2 hosted per-person control plane (`host/`), live phone-to-phone onboarding, and `deploy/gcp/` + `deploy/aws/` Terraform skeletons.


---

## Milestone 2 Delivery Update (Isolated Host & Phone-to-Phone Onboarding)

Completed on branch `unified-open-zaum`:
- Isolated Per-Person Host Control Plane (`host/{__init__,store,provisioner,onboarding,app}.py`)
- Live Phone-to-Phone Onboarding Handoff (`HostControlPlaneHandoff` in `outsides/face/handoff.py` & `outsides/face/app.py`, TwiML transfer webhooks, single-use claim token with `owner-token` rotation)
- 1-Click Self-Host Export (`POST /v1/host/people/{person_id}/export-bundle`)
- Portable GCP & AWS Terraform Skeletons (`deploy/gcp/`, `deploy/aws/`)
- Verified in `tests/test_host_control_plane.py` and `tests/test_deploy_terraform.py`.
