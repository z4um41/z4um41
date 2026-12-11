Approved: Owner, 2026-12-04, build plan PR #273

# Order conversation blocks

Present existing Matrix conversation windows by last activity, oldest first, with waking conversations last. Each block keeps its existing summaries and raw messages with timestamps. Mark the waking messages. Keep reply_targets as replied-to events, not contacts.

This slice changes presentation only: no summary is written, rewritten or discarded by ordering. Conversation selection, the Fibonacci schedule and range labels, focus and profiles follow separately. Check actual inside contexts, unchanged non-waking blocks,  and the deploy turn's saved context.
