## Evidence and decision

The existing input places room history before internal dialogue, and marks new
messages inline. A current Matrix wake can consequently be far from the end of
the input. The existing waiting message mentions only the last request. Keep
that history and add a compact factual index at its end. Do not infer whether a
message addresses this being, or whether an outside worker is alive.

Read the trailing consecutive inside turns from the full observed dialogue,
before history summarization. State only that no outside answer follows those
turns. This is not a per-request completion tracker: one outside answer can
cover several requests, and no claim of exact acknowledgment is introduced.

The index lists event provenance without repeating untrusted message bodies or
assigning a recipient to private wakes. Delivery facts remain true whether the
model chooses to speak or stay silent. They do not cause dispatch or retries.
Existing tool guards remain authoritative. The index describes the snapshot
used for input, not live queue state throughout subsequent tool steps.

## Verification and release

Offline tests verify history preservation, event/source distinctions, trailing
request facts, absence of implicit delivery and continued private-note behavior.
They do not prove that a model will use send_matrix or avoid duplicate requests.

Peer review precedes merge under Owner's standing merge authorization. After
deployment, inspect natural turns: distinguish tool availability, actual Matrix
receipts, and duplicate requests. Keep #47 open until user-facing delivery has
real evidence. Do not manufacture phone actions or paid model trials for this
change. Revert this commit to remove the index; no data repair is required.
