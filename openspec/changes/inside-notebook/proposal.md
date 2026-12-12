Approved: Owner, 2026-12-02, chat

# An inside's private Matrix notebook

Owner, 2026-12-02:

> let's formalize it so that it both gets written, then gets re-presented to the agent via its context using the same decaying summarization pattern used on its internal dialogue, and same injection into both semantic memory, and indexed summaries so it can also call into this specific personal per-side memory store, (at least, its here for an "inside" side) - it's own private notebook. we don't need to change much about its prompt except to include of course this new faculties / memory tool, and explain if it outputs text that isn't wrapped in tool call directions of some kind, its just privately jotted down for itself

After reviewing Matrix rebuildability, Owner chose:

> nice, yeah do it as matrix messages

Every nonempty assistant text, including text alongside tool calls, becomes a
message sent with the inside's own token to its notebook. Use a separate room:
Prime's schedule/self room includes Owner. Only the inside and infrastructure
indexer belong to its notebook; notes never wake it.

Show the notebook each turn through the existing history layers, independently
of incoming rooms, and include it in passive semantic recall. Keep search_memory's
definition unchanged: its existing room scope searches the notebook. Turn facts
name that room and describe where text goes. No new tool or tool re-grant.

Save the model decision before sending. A failed notebook send stops that attempt
visibly and retries the same saved decision/Matrix transaction before tools or
new inference. Turn notes remain in the existing work/turn record.
Loop turn 53 ("OK") stays in being.loop_turns; no historical note is republished.

No architecture edit: Matrix is the notebook record. Each inside provisions its
own room at startup using its own token, only when alias lookup returns 404.
The indexer joins its invitation with its own token. Startup waits up to the
configured notebook.join_timeout_s (60 seconds in shipped configs), and refuses
unexpected membership or a join timeout. Missing configuration refuses startup.
