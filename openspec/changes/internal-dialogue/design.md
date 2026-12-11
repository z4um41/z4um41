# Design

Ratified by Owner, 2026-11-15. This describes the boundary and the mechanisms that
enforce it. It is not an implementation plan.

## Boundary

| What | Outside's access |
|---|---|
| Its dialogue with its own inside | Read and write through the being API, with history |
| Matrix | None: an outside has no Matrix account |
| The inside's conversations with Owner, people or other beings | None |
| Other beings' stores and ЗАУМ semantic memory | None |
| A ЗАУМ service | Only what an explicit grant names |
| The recovery channel | Always, even when revoked; appeal, health and needs only |
| Its own tools and work outside ЗАУМ | Its own; ЗАУМ does not control them |

The inside relays selected context by writing it into the dialogue. The outside
then holds that message and nothing else from the source conversation.

## Dialogue in the being's store

The store already gives this: `being.dialogue` is append-only, row security lets
each side's role insert only its own rows, and an insert trigger queues each
message for the other side in `being.queue` (`source_key 'dialogue:<id>'`).

- **Migration (per being).** `session_id` becomes nullable for continuous rows.
  New columns: `transaction_id` (unique per speaker, so a retried send returns the
  first row), `reply_to` referencing `being.dialogue(id)`, and `sources` and
  `funding` (jsonb, refused on outside rows). The enqueue payload adds `reply_to`,
  `sources`, `funding` and `created_at`.
- **Endpoints.** `POST /dialogue` takes `{body, transaction_id, reply_to?,
  sources?, funding?}`; the sender is the authenticated side; `sources` or
  `funding` from the outside is refused with 403; a repeated `transaction_id`
  returns the stored row, and the same id with a different body is refused with
  409. `GET /dialogue?after=&limit=` lists continuous messages in id order.
  `GET /dialogue/{id}` returns one.
- **Interface.** `dialogue.BeingDialogue` keeps the methods the runtimes call on
  `MatrixDialogue` (send, receive, side check, stop record), with
  `scope "dialogue:<being>"`. The peer wakes from its queue work, not a Matrix sync.
- **Configuration.** Each side's `dialogue` becomes `{"being": "<name>"}`. The
  outside's config and unit lose `matrix_id`, homeserver and Matrix token. The
  inside keeps them for its conversations with people and its self room.

## Workload identity and tokens

**Outsides ЗАУМ runs.** A token broker runs on each host that runs outsides
(primary-host, workstation). An outside asks it over a local Unix socket. The broker reads
the caller's peer credentials from the kernel (`SO_PEERCRED`: uid, pid) and maps
the pid to its systemd unit, then looks that unit up in the outside registry. An
unknown caller is refused. There is no secret in the outside. The broker signs
the tokens it issues with a key that never leaves the broker; where the host has
a TPM, that key lives in it and cannot be exported (unverified per host).

**Outsides running elsewhere.** The outside presents its platform's signed
identity token (an OIDC token from GitHub Actions, GCP and the like). The ЗАУМ
token service verifies it against that platform's published keys, checks the
issuer, subject and audience against the registry, and exchanges it for a ЗАУМ
token. Which platforms are accepted is open decision 4.

**The ЗАУМ token.** Short-lived (open decision 1), naming the outside, its being,
its current grants, the context it was issued for, and the public half of the
session key the outside generated for it.

## Factors on every call

1. **Identity:** the token was issued against a verified workload identity.
2. **Possession:** each request carries a fresh signature with the session key
   (DPoP, RFC 9449), covering the method, URL, time and a nonce. A copied token
   without the key is refused.
3. **Context:** the request comes from the host, socket or address the token was
   issued for.
4. **Grant:** the operation and data are within the token's grants.

**Step-up through the inside.** Spending, a new grant and use of a stored
credential each need a fresh authorization signed by the inside in their
dialogue, naming the operation, its limit and an expiry. The most sensitive
operations (to be listed at ratification) need Owner's authorization instead.

## Continuous evaluation and revocation

Every call an outside makes to any ЗАУМ API passes one evaluator, which records
it (outside, token, operation, result, time) and checks it against the token.

- **Identity signals:** a failed proof of possession, a request from the wrong
  host or address, a token used after its outside was deregistered.
- **Behaviour signals:** a rate far above the outside's recent pattern, repeated
  attempts outside its grants, calls unrelated to the inside's current request.

A revocation adds the token to a deny list that every service checks on every
call, so it takes effect on the next request. The broker and token service issue
no new token for that outside until the revocation is cleared (open decisions 2
and 3). The outside receives a refusal that says it was revoked and why. The inside
gets the same record as queue work, and the evaluator posts it to the alert room. Short token lifetimes are the backstop
if a revocation is missed.

## Alerts over Matrix

Owner's view of all of this is through his Prime, voice to voice first (ratified
2026-11-15): Prime has read access to the alert room, the internal dialogues and the call records, and
answers his questions about them. Owner can inspect Matrix directly but does not
need to. Prime is reachable by voice, including over an ordinary telephone
line (POTS), and a person can be onboarded entirely by phone without ever using a
website. Dashboards and settings are also available in a browser and an app (Owner,
2026-11-15).

Monitoring reaches people and insides the way everything else in ЗАУМ does: as
Matrix messages (Owner, 2026-11-15). The evaluator posts every revocation, every
alert from a behaviour signal, every clearance and every recovery-channel message
to an alert room. Insides and Owner subscribe as ordinary Matrix users and act on
what they read there. Outsides have no Matrix account, so they never see the
alert room.

**The inside watches its outside.** The inside sees what its outside does for it,
so it is the first to notice when something is wrong: wrong results, silence,
requests it never made. It reports that in the alert room in its own words, and it
can revoke its outside's token itself, with the same effect as an automatic
revocation. It reads its outside's call records and alerts as part of its own
work.

**Escalation when the inside cannot.** If the inside itself fails (it stops
answering, or its outside's alerts go unreported), its parent being notices from
the same alert room and its own view of its children. The parent acts within its
authority. If the parent is Prime, the person's primary being, Prime may try to
fix the problem itself and may ask its person for help (Owner, 2026-11-15). Each
step is a Matrix message, so the chain stays visible.

**Needs rise until someone can grant them.** Asking for help is ordinary work,
not only failure handling. Typical requests are access to something, an
introduction or someone asked for something, and permission to ask someone (Owner,
2026-11-15). An outside states a need to its inside in their dialogue (or on the
recovery channel when revoked). The inside grants it if it is within its
authority; otherwise it asks its parent, and so on up to Prime, which asks its
person: "I need your help to ...". Each request says what it unlocks and why. Each
grant or refusal is recorded with who decided, and a grant takes effect as an
explicit grant on the outside's next token.

A person's decision counts only when it is verified against that person's
authenticated principal, independently of Prime or any model: for Owner, the
existing owner binding and owner confirmation path. Prime relays the request and
the answer; it cannot record a decision on its person's behalf. The grant names
the decision record it came from, and its scope is exactly what that decision
states.

What the alerts do not yet cover is asked for in conversation: an inside or Owner
says in Matrix what they want watched, and a maker or an inside with the right
grant adds the signal. The evaluator's signals and thresholds are recorded, so
every alert names the signal that raised it.

## Recovery channel

One narrow endpoint stays reachable to a revoked outside.

- **Authentication:** workload identity alone (broker or platform token), with no
  ЗАУМ access token, so a revoked outside can still prove who it is.
- **Operations:** `appeal` (it believes it was revoked wrongly, with its account),
  `health` (its own status) and `needs` (what it requires to continue). Nothing
  else: no dialogue, no service, no data.
- **Delivery:** each message is stored, queued to its inside as data, posted to
  the alert room, where Prime reads it for Owner. The inside re-evaluates and clears or keeps the revocation
  within its authority; otherwise Owner does.
- **Limits:** size and rate limits per outside; an outside that floods the channel
  is muted there, and the mute is recorded and shown to the inside and Owner.

## Optional outside data service

A proposed ЗАУМ service, granted per outside:

- **Archive.** Raw storage of files and documents the outside collects or
  produces, in a namespace that belongs to that outside.
- **Index and search.** Search over that namespace only. The index applies the
  same namespace checks as raw storage, and each result links to its raw record
  and provenance.
- **Credentials.** Storage for credentials the outside uses for external work,
  encrypted at rest and kept out of model context and ordinary logs by default.
- **Separation.** No access to the inside's conversations, other beings' data or
  shared memory. Sharing across outsides needs its own grant.

Open questions: whether the credential service returns secrets or performs bounded
use on the outside's behalf; retention, export, deletion and recovery; credential
provisioning, rotation and revocation; the exact MCP operations. A black-box
outside can misuse whatever it can read, so admission and grant scope stay explicit.

## Rejected options

A Matrix identity per outside (earlier revisions of this pull request). Tuwunel
1.9.4 on primary-host offers no per-account restriction, so an outside's account could
join or create other rooms. A ЗАУМ client-API gateway or Synapse with a
spam-checker module could enforce one room, but both add a Matrix surface that the
token design does not need, and Owner chose to keep Matrix identities inside
(2026-11-15).

## Not changed

Matrix rooms between insides and people or other beings, the self room and its
schedules, owner confirmations, and the session API used by roe and the model
doctor until they convert.
