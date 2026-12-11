# Design and implementation boundary

## Conversation roles

The inside's question comes from the conversation it is having. The outside
investigates that question through its available apparatus, explains the evidence
and its limits, and returns it to the inside. The inside decides what the evidence
means for that conversation. Watches may initiate an observation, but do not
replace answering a specific request. Neither side needs a fixed writing format.

Context describes these roles as facts. Conversation quality needs observed
exchanges and semantic review; checking for bullets, tables or emoji cannot
establish it. Owner liked some earlier use of emojis. His objection is the data
inventory taking the place of a conversation, not those expressive choices.

## Freshness evidence

Source observation time, read/attempt time, outcome, and response time are
separate. Freshness belongs to a source and observation type, not to the whole
being. A working service check does not freshen an aircraft position. Historical
queries retain their selected interval. A successful empty observation is not a
failed read. A read of an unchanged old snapshot is successful access, not proof
of new data. A source clock ahead of the reader is reported, not clamped to zero.

The first implementation shows `sky_now`'s decoder snapshot timestamp, read time
and signed age before the aircraft list, and archives both times. The 15-second
filter is explicitly relative to the snapshot. Each returned aircraft preserves
its last-message age; positions preserve their separate `seen_pos` age when
available, or null when unknown. No freshness threshold or automatic poll is
introduced. Invalid/missing source timestamps fail visibly.

The complete capability still needs durable, source-scoped attempt records with
stable request/work references, separately retained last successful evidence,
explicit failed/pending/unknown outcomes, and an inside context renderer that
computes age at composition. Exceptions are currently ordinary tool-result text;
this change does not pretend that text is a machine-verifiable outcome record.
An interrupted attempt with no completion is unknown, not a successful refresh.

Context must distinguish “no refresh recorded since observation T” from “a
refresh failed at A; the last observation is T”. A claim of continuous inability
for X time needs a recorded failure interval, not merely the age of old data.
Durable records must survive retries/restarts and cannot be reconstructed from
fluent model narration or the newest dialogue timestamp.

## Verification and rollout

Offline tests exercise fresh, old, repeatedly read, empty, future-clock, missing,
invalid and failed-read snapshots plus separately aged positions. They use a
local temporary file/database and fake archive; no live receiver or model call.
Prompt changes express role facts but do not prove semantic compliance.

The admission suite needs conversations that request a narrow investigation,
follow up without restarting a full report, and distinguish old evidence from a
failed or unattempted refresh. Preserve source evidence in the grading record.

This initial change affects the planes outside and its inside-about context.
The longest-prefix deployment mapping selects `skywatch-planes` for the tool
and prompt changes. Add the missing exact mapping for `inside_about.py` to
`skywatch-inside`, since that module is imported by the inside at startup.
Together this change restarts those two Skywatch processes only. No database migration or
live schedule edit. Peer review and release approval remain separate.
