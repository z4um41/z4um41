Approved: no

# Ground outside investigations in the inside's conversations

## Why

Owner clarified that an outside interprets its domain for its inside and answers
specific requests arising from an ongoing conversation. The inside thinks about
that evidence in relation to the conversation with Owner, another agent, or a
shared room. An outside report is not a draft to forward automatically.

Skywatch's live 10:30 PM Pacific message was more readable than preceding tables,
but remained a data dump. Its recorded turn (2128, work 2031) sent a report under
a new time heading without asking the outside for new observations. This shows
that readability, source freshness and conversation quality are distinct.

There is also a concrete source defect: `sky_now` archives the snapshot's `now`
but describes the visible result as aircraft heard in the last 15 seconds. A
successful read of an old file can therefore look like current evidence.

## What changes

Specify request-driven investigations, narrative evidence for the inside,
conversation-aware replies, and independently recorded freshness. First implement
the snapshot timestamps/age and factual role context for Skywatch. Durable
attempt outcomes and their rendering for the inside remain explicit follow-up
work, not claims made by this initial implementation.

Related: #70 conversation admission, #72 its runner, #73 provenance, #78 session
binding, #80 inside retries. This change does not close those issues.
