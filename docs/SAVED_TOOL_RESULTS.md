# Saved tool result references

Both reference context builders attach a `source` to each tool result: work ID,
invocation ID and SHA-256 of canonical JSON containing the tool, arguments,
status and complete output. The stored work remains unchanged.

`read_work_result` retrieves pages of that JSON through the caller's own signed
being API. The API enforces side-scoped row access; the reader also checks the
returned work ID and side. It requires exactly one matching invocation and result
and verifies the digest before returning text. Offsets count Unicode characters;
concatenate pages before parsing JSON. Each page carries the full-result digest,
length and next offset. The tool describes its 12000-character per-page maximum.

Insides require an explicit `read_work_result` tool grant. The owned Skywatch
outside includes this reader as application bookkeeping; this does not establish
a tool registry for arbitrary outsides or let them read another agent's work.

This implements source retrieval for #95's context-window composition under the
four-field-context change. Tests reconstruct Unicode results across pages and
check scope, identity, digest, duplicate/missing records and revoked inside grants.
They exercise the existing signed API client seam, not a new production access
check. Production RLS remains the underlying authority.

The reference composer uses these references only when this reader is available.
It preserves the exact incoming message and reports an unfit irreducible context
rather than silently cutting content. The reader loads
one full work record before returning a page; this bounds model-visible output,
not server memory or the size of the internal API response.

## Provider call IDs across rounds

A provider may reuse a tool-call ID in a later response. Before saving a new
model decision, both reference sides bind its calls to distinct IDs within the
work record. An unused ID stays unchanged. A reused ID gains the first available
`~N` suffix, avoiding all earlier IDs and every raw ID in the new batch. Save
that decision before executing any call; retries use its persisted IDs and
existing transaction identities. The model-step record retains
`provider_tool_calls` alongside the bound `tool_calls` for inspection.

Duplicate IDs within one provider response still fail before any effect. Existing
ambiguous saved work is not rewritten. This carries forward the cross-batch ID
reuse requirement from #80/#87 into continuous dialogue; it does not prove every
legacy retry or malformed-order scenario from those PRs.

`tests/test_reused_invocations.py` exercises both actual reference runtimes:
two rounds reuse an ID, the second decision is saved before an interruption,
restart sends its distinct second message without repeating the first, and both
results remain separately addressable. Fixtures use no live Matrix or inference.

Before resuming any saved action, both reference runtimes validate the whole
saved message sequence. Results must match each batch's invocation order; orphan
or repeated results, duplicate invocation identities, and a new input/decision
inserted before a pending batch finishes are refused before tool execution or
inference. A valid partial batch resumes only its unfinished suffix. Refusal
preserves the record for owner inspection; it does not rewrite or discard it.
`tests/test_saved_batch_order.py` covers those cases for both sides and carries
forward the malformed-order guarantee from #80/#87. This is a sequential tool
contract; it does not claim support for parallel result ordering.

The inside retry regression also combines partial completion with new Matrix
input and a second interruption before the pending send. It covers both queue
serialization shapes (with and without the newer payload envelope). On final
resume, the original decision still replies to its original event, each action
appears once, and the next context contains the original and new event once each.
This is `test_pending_reply_uses_original_input_when_new_message_joins` in
`tests/test_inside_retry_identity.py`. The new runtime reconstructs incoming
context from durable queue events and the saved decision context; it does not
append the old implementation's input-checkpoint messages. These fixtures verify
that replacement, not a migration of ambiguous legacy records.
