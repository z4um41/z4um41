## Context

`history/layers.py` keeps raw items and fixed-stretch summaries per history
scope, each made once. Count stays logarithmic; length was unbounded.

## Decisions

The allowance is per history scope, advisory, and stated as such to the model.
It is half the side's target, divided by two blocks per level times the levels
present, at three quarters of a word per token. These are heuristics, named in
`summary_room`'s docstring, not token accounting. An inside that shows several
scopes gives each the same allowance; nothing sums them yet.

A budget must be a positive integer. Omission means "read the setting"; zero,
negatives, booleans, floats and strings are refused before any model call.

A summary that exceeds its allowance is stored as written. Nothing truncates.

## Risks and verification

Models may ignore the allowance; `being.summaries` lengths after release are
the measure. Old long summaries persist until they fold into the level above.
Offline tests cover the arithmetic, the stated allowance, invalid explicit and
configured budgets, and storage of an overlong summary.
