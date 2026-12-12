Approved: no

# Assemble four-field context for each agent side

## Why

Owner clarified this design on 2026-11-14 after inspecting Skywatch's scheduled
reports. Context must preserve the conversation, not merely the history of the
agent talking to itself. Each inside and outside needs a simple, explicit
assembly from stored state, incoming messages, memory retrieval and tool results.

## What changes

Use exactly four logical fields: `self`, `situation`, `tools`, `results`.
Give each conversation its own progressively summarized history and raw-source
links. Surface associative semantic memories alongside incoming messages, and
provide tools for deliberate scoped search and full-history retrieval.

An inside wakes through Matrix or its internal dialogue with its outside.
A scheduled self-message arrives through Matrix, not a third wake path. The
inside can talk to its outside, speak in Matrix, or remain silent, using its
available tools, or none. Internal dialogue is continuous: neither side closes
it or requires an open session to speak.

Treat each agent as a standard inside plus a replaceable outside application.
The outside's only Zaum communication and command/control interface is its own
inside. Require deterministic conformance tests for both incoming directions,
optional messaging, other tool use, silence and continued dialogue. Build Prime and Skywatch together offline. Activate Prime first, then rebirth
Skywatch through its lifecycle API after owner approval. Other agents stay stopped.

## Impact

This is an agreed target contract, not an implementation or deployment claim.
It applies internally to insides and our owned reference outsides. Arbitrary
outsides are black boxes admitted by observable Matrix behavior and stated trust
criteria; their context or tools cannot be universally inspected or prescribed.
Superseded (Owner, 2026-11-15): MCP is not a mandatory Zaum boundary. Where the inside↔outside
dialogue lives, and how an outside reaches Zaum, is pending Owner's ratification of
change internal-dialogue. The extensible uniform tool system applies only to insides.

See [reconciliation](reconciliation.md) for issue ownership, existing PR disposition,
implementation slices, evidence limits and release gates under issues #92–#99.
It does not add a scheduling agent, prescribe a reporting cadence, reset memory,
or authorize a deployment. The work here is specification only.
