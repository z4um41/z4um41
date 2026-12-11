## Context

Private schedules and outside responses have no Matrix reply target. The current
runtime advertises reply anyway, then refuses it. Scheduled room messages send
literal text, which is distinct from asking an inside to compose a report.

## Decisions

Filter the model's tool list per work item without mutating the shared catalogue.
Any Matrix event in a mixed batch keeps reply; dispatch uses the existing newest
Matrix-event rule. Resumed stale tool calls retain rejection and never select a
room implicitly. Leave explicit scheduled room messages supported. Repair only
the two diagnosed jobs by cancelling and appending, with identity/content/cadence
checks and atomic rollback; retain original destination and next due time.

## Risks and verification

Availability constrains an invalid choice, not report quality or delivery intent.
Offline tests cover scheduled-only, outside-only, mixed causes, rejected stale
calls and exact model-call records. Data repair is separate from code deployment
and requires a backup, stopped scheduler, peer review and owner approval. Verify
live delivery through naturally occurring events after release.
