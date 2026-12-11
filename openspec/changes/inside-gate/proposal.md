Approved: Owner, 2026-12-05, chat

# The inside's gate

Owner, 2026-12-05:

> an inside must have a primative called the gate. its a field it can read each round and use a tool to edit, and it tells / sets it settings for its waker, a cheap inference or even set of determinstic rules about messages from what / whom will wake a sleeping prime / given agent.

> some incoming messages to matrix from dumb outsides should not, for instance, wake prime.

> the waker's model or lack thereof is parameterized, as via the universal model calling adapter, all 'models' are. they can be as cheap or costly as needed / desired for a given call. they're always instrumented such that they're always evaluated and always subject to change

Owner's dependency rule, 2026-12-05:

> there should be no waits trying to predict the time some process they depend on but don't control might take

An inside sees its current gate in every context and changes it with
`update_gate`. Propose a separate tool: gate settings are not the being's
self-description, and `update_self` keeps its existing definition and grants.
The new tool needs an ordinary inside grant.

The gate includes a changeable waker model setting: `none` uses plain rules;
a selected model uses `/v1/model-calls` through the universal model calling
adapter. With `none`, the rules use the adapter’s function route without model
inference, with the same input/output recording. Every such call is metered, attributed to the being, and recorded with
the same instrumentation for evaluation and model changes as other calls.
There is no separate model path or fixed cheap-model restriction. A failed
model call fails visibly rather than falling back to rules.

Plain rules can match message metadata, including room and sender. The being
writes its settings; this change supplies no wake rules for
Prime or any other being. A newborn explicitly starts with a gate that admits
all messages which today's runtime would queue. Existing insides receive that
same initial state once when adopting the gate, with model `none`.

Record the gate as Matrix state in the inside's notebook, written with its own
token; context shows that value and its revision as facts. This fits Matrix as
the record without a new independent content store or architecture edit.

The waker runs in the inside's existing process before wake-queue admission,
without starting an inside turn. A waker model call is an admission evaluation,
not an inside turn. It can listen while no inference turn is
running; owner stopping or freezing a process remains a separate boundary.
Gate updates take effect for subsequent admissions and do not themselves wake
the inside. The gate does not poll for another process or estimate its readiness
with a timer; continuation follows a concrete completion or readiness signal.
A failed read, evaluation or write is visible, not an implicit
admission or successful hold.

Held messages remain in Matrix. Durable source references and admission state
survive cursor advancement and restart. The next admitted turn includes them
as observed history, not wake causes, with their conversations represented by
the normal raw/summary windows and source links. Holding a message does not
remove it from indexing or memory access. Retry must neither lose held input
nor create another wake for the same admitted event.

Every adapter call records its full input, including supplied context, and
its returned output, whether a model or function answers. The parsed reply is
sufficient; no raw provider response is added. Current media paths still omit
these records: repair them in this same implementation, with fixture checks
for look, transcript, speech, image, voice, video and sound. Historical missing
payloads remain missing; do not manufacture them.

Check an initially open gate, a being's edit reflected next round, a held
message causing no turn, its presence on the next wake, and restart/retry across
admission. Check that `none` makes no model inference and that a selected model
uses `/v1/model-calls` with metering, attribution and evaluation records, even
when its decision is to hold. Test changing the model setting, failures without
fallback, and another being attempting to edit the gate. Use fixture rules and
models only. No runtime implementation or production changes in this PR.
