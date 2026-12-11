# Model-specific context accounting

`context_window.LocalChatWindow` counts a text chat using a local fast tokenizer
and its chat template. It is the accounting prerequisite for #30/#95, not a claim
that the reference runtime already composes every request to fit.

A profile names one route, its positive window size, and the source establishing
both its window and rendering. Supply a directory containing only tokenizer and
rendering artifacts, with a SHA-256 manifest for every file. The loader verifies
all bytes and loads a private copy with `local_files_only=True` and
`trust_remote_code=False`. It downloads no artifacts or model weights and runs no
inference. Dependencies are pinned in `requirements.txt`.

`measure(payload)` renders messages and native tool definitions through the pinned
chat template with the assistant generation prefix. It tokenizes without
truncation and returns input count, output allowance, fit, route/window/source,
artifact fingerprint, library version and canonical-request fingerprint.
`require_fit(payload)` raises `ContextOverflow` with that accounting when input
plus reserved output exceeds the window. It never trims a message to make it fit.

The first adapter supports text-only role/content messages, native tools,
`max_tokens`, temperature and top-p. Other options, multimodal parts and message
extensions fail explicitly: their provider rendering needs a separate verified
rule. In particular, structured-output schemas must not silently disappear from
input accounting.

## Evidence and remaining work

Tests build a tiny actual fast tokenizer and template locally, then load them
under the network guard. They verify template/tool overhead, output reservation,
changes after adding quote/results, artifact mismatch, unpinned files and
unsupported payload refusal. This proves accounting against those artifacts.

Before enabling a real route, establish that its serving implementation uses the
same rendering and tokenizer. A hosted router's model name alone does not prove
this; pin the applicable artifact revision and provider evidence. No real route
is enabled by this module, and no production tokenizer profile is configured.

Still required: integrate measurements with model pointer/fallback selection;
compose history at whole-summary/source resolutions to the remaining input room;
preserve current results through explicit raw-source retrieval when compacted;
count again after adding quote/limit metadata; and enforce the final request at
dispatch. Missing accounting must refuse a route, not use a character heuristic.

The implementation follows Hugging Face's [chat templating interface](https://huggingface.co/docs/transformers/main/chat_templating),
which applies the model's template before tokenization. Local counting is not
independent evidence that a remote provider renders an identical request.

## Saved-output composition

`context_composition.compose(context, counter, max_tokens)` measures the complete
four-field payload plus native tools and the output allowance. Supply the final
context, including its informational quote, and a route's verified local counter.
If needed, it replaces large saved tool outputs with source references usable by
`read_work_result`. It only accepts replacements that reduce the measured token
count. The original context and saved work remain unchanged.

The reader must be available in the context's tool list. The newest retrieval
page remains inline so the next model round can read it. Self, incoming facts,
tool definitions, arguments and statuses are preserved. If these cannot fit, the
composer raises a measured overflow rather than slicing content. It returns the
chosen context, exact final accounting and a reduction record for the caller to
persist outside the measured request.

Both reference runtimes now call `prepare` before chat dispatch. It adds the
informational quote, then measures that complete context through authenticated
`/quote` calls. `QuotedCounter` selects a fitting route when available, otherwise
the first measurable route, and keeps that route for token-count comparisons.
It never compares counts from different tokenizers as one window. After a real
reduction, it removes the old quote, obtains fresh price information for the
reduced request, and measures the full context with that quote included. It only
repeats when another saved result was replaced, so the number of reduction cycles
is bounded by the available results. These checks perform no provider inference. Each saved model step records final fit evidence
and reductions separately from the measured context.

An irreducible or unmeasurable request produces a durable `context_unfit` work
record, distinct from `allowance_refused`. Reclaiming that work after a crash
performs no more quote, model or tool calls. Owner-facing context-stop notices
and explicit recovery still need to be integrated. Oversized individual sources still produce an explicit unfit result; automatic
fragmentation is not implemented. This is a stated input limitation, not a claim
that every possible source can fit every model window. The model API
must independently measure the final request and each fallback at dispatch.
Tests use real local fixture tokenizers, including exact fit accounting, source
retrieval after reduction, absent reader grants, irreducible incoming data and
preservation of the newest retrieval page. They do not prove provider equivalence.


## Summary input fitting

Owned references supply an explicit summary output cap to `Layers`. With that
cap, each summary candidate obtains a quote and per-route fit measurement for
`kind=summary` before synthesis. On measured overflow, the batch halves at source
item boundaries until it fits or reaches one item. Unsupported rendering or a
missing profile does not trigger smaller-batch attempts. A single unfit item
raises `RequestUnfit`; the runtime records its distinct durable context stop.

Only successful complete summaries are stored, with the exact consumed source
IDs. Raw history is unchanged. The outside's per-work model facade carries its
work and request attribution through summary quotes and calls. The model API independently
checks fit and reserves spending at dispatch. Legacy callers without the explicit
output-cap configuration retain their old path; they are not admitted references.
This does not yet coarsen recent history merely because the assembled chat is too
large, nor split a single huge raw message into separately retrievable fragments.


## Conversation pressure

When saved-output reduction cannot make chat fit, `prepare` can ask the reference
history builder to summarize an older raw prefix within one Matrix conversation
window. It requires the summary expansion tool, preserves the newest raw item,
and never combines rooms or threads. The summary uses its own measured route and
output limit, and the outside's work-bound allowance. Persist the exact covered
source IDs before replacing the prefix; the original Matrix history is unchanged.
Then quote and measure the assembled chat again.

Each raw-pressure step consumes at least one older raw item. Once only the newest
raw item remains, same-level summaries can merge into a higher level. Every merge
requires at least two children and records their IDs; expansion can descend each
level to the original events. This also prevents the ordinary history builder
from promoting one child repeatedly when a summary batch overflows. Raw steps
are bounded by older raw items; summary steps strictly reduce displayed count. A summary need not be shorter in tokens; if synthesis does not
make the remaining context fit, it still ends in an explicit unfit result rather
than repeatedly summarizing the same prefix. Tests expand pressure summaries
back to original events and verify independent conversation windows. A single
remaining raw item per window is protected. This can still stop when a protected
source is oversized or no same-level pair fits the summary route. Individual
source fragmentation is not implemented.
