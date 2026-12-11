## Decisions

Correlation comes from the queue, not adjacency. A unit of outside work is
claimed with the inside turns it takes (`work.events`), including turns joined on
resume. Its reply records their dialogue turn IDs as `refs.answers`, limited to requests of
the session the reply is said in: sequence numbers are session-local, and one unit
of work can hold events from more than one session. When that
reply wakes the inside, each listed request's `refs.asked_for` names the Matrix
messages it was made while handling. Interleaved requests, where B arrives while
A's work runs, therefore resolve to their own sources.

An answer without `refs.answers` (made before release) names no request. Nothing
is inferred from turn order, consistent with `expose-current-wake`.

The index states facts: which request, which Matrix message, which room, and
that nothing of the answer has been sent there. It sends nothing itself.

## Risks and verification

A unit of work that took several requests answers all of them in one reply; the
index lists each. Offline tests cover the single-request path, the interleaving
of two requests from different rooms, an answer without provenance, and a
request made on a private wake. Live verification is the admission rerun (#72).
