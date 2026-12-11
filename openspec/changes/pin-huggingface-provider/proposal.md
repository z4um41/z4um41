Approved: Owner, 2026-11-17, chat

Ratified at commit 15ce8c1b4491eb406b10a1ac0b59b893c5218378 (Owner, 2026-11-17, chat: "oyeah 158 is fine"). This revision records that and changes nothing else.

## Why

The #99 trial requires one quoteable provider route with no provider failover.
The model API currently sends Hugging Face a bare model id, which lets the
router choose and retry across serving providers. HF supports pinning one
provider with a `:provider` model suffix, but the allowance ledger currently
looks up that suffix as part of the model id and refuses the route as unpriced.

## What Changes

- A funded chat route may use `huggingface/<model-provider>/<model>:<serving-provider>`.
- The API forwards that exact model id to Hugging Face. A failed pinned provider
  is an error; Hugging Face does not replace it with another provider.
- The allowance quote looks up the unsuffixed model id, restricted to the
  named serving provider. It refuses before dispatch if no active price row or
  context bound exists for that provider.
- Unpinned routes keep their existing router selection and conservative quote
  across active provider rows. The route fit profile remains exact to the full
  pinned route. Pointer fallbacks remain explicit; #99's one-route plan uses an
  empty fallback list.

This is a directly required #99 precondition. It does not change any live
pointer, allowance, provider setting, or running agent.

## Capabilities

### New Capabilities

- `model-route-accounting`: provider pinning is included in the route identity
  and its quoted price source.

## Impact

Changes `apis/model/allowances.py`, provider-route tests and the model API's
capability contract. It adds no database migration and performs no provider
request in tests.
