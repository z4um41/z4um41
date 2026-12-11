Approved: Owner, 2026-11-15, chat

Superseded in part: Owner, 2026-11-26, chat. The dialogue between an inside
and its outside lives in Matrix, not in the being's store. The outside
still has no Matrix credential: the Zaum API acts as the outside's virtual
Matrix user through an application service, in a pair room with its own
inside only. See `docs/ARCHITECTURE.md`.

Ratified at commit fb0d2257c865ddd812bfc2fac0086aa7ac75cd7e with these choices
(Owner, 2026-11-15, chat): decisions 1, 2, 3, 4 and 6 as proposed; decision 5
changed: Owner's view is through his Prime, voice to voice first. He asks Prime
about anything, and Prime
reads the alert room, the internal dialogues and the call records for him. He can
still inspect Matrix directly, but does not need to. This revision records those
choices and changes nothing else.

## Status

Owner's decisions recorded so far (2026-11-15, chat):

- An outside has no Matrix account. Matrix identities stay inside ЗАУМ, with the
  insides. This follows from his earlier rule that an outside connects only to
  its own inside, and from the finding that primary-host's homeserver (Tuwunel 1.9.4)
  cannot restrict one account.
- Outsides reach ЗАУМ like ordinary API clients, authenticating the way workload
  identity federation (WIF) does: no long-lived secret in the outside, only
  short-lived tokens issued against a verified workload identity.
- Every call is evaluated live, and a suspect token is shut down quickly.
- Monitoring reaches insides and Owner as Matrix alerts they subscribe to; gaps
  are filled by asking for them in conversation.
- An inside reports what is wrong with its outside. If it cannot, its parent
  notices; Prime may fix the problem itself or ask its person for help.
- Asking for help is ordinary work: needs for access or permission rise through
  the inside, parents and Prime to the person until someone can grant them.
- An outside that is knocked off wrongly has a narrow channel to ask for
  re-evaluation and to report its health and needs.

An earlier revision merged in #136 carried `Approved: Owner, 2026-11-15, chat` for a
being-API dialogue; later revisions on this pull request proposed a Matrix
identity per outside. Neither approval carries over. Nothing in this change is
approved for implementation.

## Why

A being's inside and outside talk to each other constantly, and an outside may
need other ЗАУМ services. The boundary decides what an outside can reach, who can
speak in the dialogue, and who can authorize spending. A Matrix account per
outside cannot be held to one conversation on the current homeserver, and a
long-lived key or token inside an outside can be copied anywhere. ЗАУМ needs a way
to give each outside exactly the access its identity and current work justify,
for minutes at a time, and to take it away at once.

## What Changes (proposed)

- **No Matrix account for an outside.** Matrix carries the insides' conversations
  with people and beings. An outside reaches ЗАУМ only through its API.
- **The dialogue lives in the being's store.** Inside and outside exchange
  messages through the being API, stored in that being's database, as the being
  already supports (`being.dialogue`, sender fixed by row security, the peer woken
  through `being.queue`).
- **Workload identity, not secrets.** An outside ЗАУМ runs gets its identity from
  a token broker on its host, which identifies the caller by the operating system
  (Unix socket peer credentials and systemd unit). An outside running elsewhere
  presents its platform's signed identity token (for example GitHub Actions or
  GCP OIDC). Either way it receives a ЗАУМ token that lasts minutes.
- **Several factors on every call.** The token is bound to a per-session key the
  outside proves it holds on each request (DPoP), to the context it was issued for
  (host, socket or address), and to the outside's current grants.
- **The inside is the step-up factor.** Anything sensitive (spending, a new grant,
  using a stored credential) needs a fresh signed authorization from the inside in
  their dialogue; the most sensitive operations need Owner.
- **Continuous evaluation.** Every call is recorded and checked against its token.
  A tripped signal revokes the token at once through a deny list every service
  checks on every call, and the broker issues no new token until the revocation is
  cleared. The outside and its inside are told that it was revoked and why.
- **Alerts over Matrix.** Revocations, behaviour alerts, clearances and
  recovery messages are posted to a Matrix alert room that insides and Owner
  subscribe to. Anything not yet watched is asked for in conversation and added
  as a signal (Owner, 2026-11-15).
- **The inside reports on its outside.** The inside watches its outside's work
  and call records, reports what is wrong in the alert room, and can revoke its
  outside's token itself (Owner, 2026-11-15).
- **Escalation.** If the inside cannot report, its parent being notices; if the
  parent is Prime, Prime may try to fix it and may ask its person for help (Owner,
  2026-11-15).
- **Needs rise until someone can grant them.** An outside's request for access,
  for an introduction, or for permission to ask someone goes to its inside, then
  up through parents to Prime and its person, until someone with authority grants
  or refuses it. Each request says what it unlocks and why; each decision is
  recorded. A person's decision is verified against their authenticated
  principal, never taken from Prime's word (Owner, 2026-11-15).
- **A recovery channel.** A revoked outside can still reach one narrow endpoint,
  authenticated by workload identity alone, to appeal, report its health and state
  its needs. It grants no access to anything else. Its messages reach the inside
  and the alert room as data, where Prime reads them for Owner.
- **Optional ЗАУМ services, by explicit grant.** Each grant names the service, the
  operations and the data. One proposed service stores, indexes and searches the
  outside's own files and keeps its external credentials, separate from all other
  ЗАУМ data.
- **Outsides stay standalone.** ЗАУМ controls only its own API and services, not
  an outside's own tools or activity elsewhere.
- This supersedes the requirements in `assemble-four-field-context` about where
  the dialogue lives. Its other requirements stand: the dialogue is continuous,
  neither side closes it, and a turn ends when a side finishes.

## Decisions (ratified 2026-11-15)

1. **Token lifetime:** 10 minutes, renewed by the broker while the outside's
   current work lasts.
2. **Who clears a revocation:** the inside clears revocations from behaviour
   signals (rate, unrelated calls); Owner clears revocations from identity signals
   (failed proof of possession, wrong host or address).
3. **Automatic revocation versus alert:** identity signals revoke at once;
   behaviour signals alert first and revoke on repetition.
4. **External platforms:** none until an external outside exists.
5. **Owner view:** through Prime, voice to voice first. Owner asks his Prime about
   anything; Prime reads
   the alert room, the internal dialogues and the call records for him. Owner can
   inspect Matrix directly but does not need to.
   Prime is reachable by voice, including over an ordinary telephone line (POTS),
   and a person can be onboarded entirely by phone without ever using a website.
   Dashboards and settings are also available in a browser and an app (Owner,
   2026-11-15).
6. **Outside data service:** specified later as its own change. Its open questions
   (secrets versus bounded use, retention, credential rotation and revocation)
   move with it.

## Ratification

Owner ratifies by naming this change and an exact commit of it, with his choices on
the open decisions, on #92 or in chat. A maker then sets the first line to
`Approved: Owner, <date>, <where>`, records the commit and choices below it, writes
the tasks, and only then starts implementation.

## Capabilities

### New Capabilities
- `internal-dialogue`: where a being's two sides talk, how an outside proves who
  it is, and what it can reach of ЗАУМ.

### Modified Capabilities

None.

## Impact

The being API gains continuous dialogue endpoints and token checks. A token
broker runs on each host that runs outsides. A token service, a revocation list
and a call evaluator sit in front of every ЗАУМ API an outside can reach. The
reference pair's `MatrixDialogue` is replaced for inside↔outside traffic, and the
reference outside loses its Matrix identity. Skywatch's cutover needs no Matrix
account for its outside. No code changes until ratification.
