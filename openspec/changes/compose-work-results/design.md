## Context

Within a unit of work the outside loop appends each tool result to its saved
messages and resends all of them on every call. Earlier work units' tool calls
and results also enter the context through the dialogue.

## Decisions

Composition happens at call time; the saved messages stay whole, so resuming,
auditing and the dialogue of later work units see every result as it was.

The pointer is structural, not inferred from text: a folded result keeps its
`tool_call_id`, and `read_tool_result` returns the saved message with that ID
from the same messages the call was composed from. An archive ID appearing in a
result's text proves nothing about recovering the result, so it plays no part.
A result whose ID is not unique among those messages never folds, and reading
an ambiguous or unknown ID is refused.

Results the model hasn't seen yet never fold: everything after the last
assistant turn stands whole, whatever the setting, so a batch larger than the
setting and a fresh `read_tool_result` reach the model whole at least once.

`verbatim_tool_results` is a setting stated to the being, starting at 8. It
must be a non-negative integer. The outside refuses an invalid value at start,
before taking work, and composition runs outside the model's error handling, so
a local failure is never recorded as a model outage.

## Risks and verification

A model may need an older result and must read it back, which costs a tool call.
Per-call `tool_results_by_first_line` and prompt tokens before and after release
are the measure. Offline tests cover composition, batch protection, duplicate
IDs, read-back, invalid settings at start, and the loop's record.
