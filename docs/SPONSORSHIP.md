# Co-Hosted Sponsorship Envelopes (`Sponsor ≠ Owner`)

Any paying host operator can sponsor isolated ZAUM stacks for friends or family (`host/sponsorship.py`). Sponsorship grants financial quota management **without granting data visibility**.

## Privacy Invariant

A sponsor can inspect ONLY:
- `guest_person_id`, `status`
- `monthly_limit_usd`, `spent_usd`, `remaining_usd`
- `local_models_only` (`true` | `false`), `byok_enabled` (`true` | `false`)

A sponsor can NEVER access a guest's:
- Matrix pair rooms or dialogue
- Memory store or summaries
- Encrypted Custody credentials (`api/custody.py`)
- Held History Witness store or private `soma`/`vital` telemetry
- `owner-token`

## Cap Enforcement & 3 Upgrade Paths

When `spent_usd + charge_usd > monthly_limit_usd` (and `byok_enabled` is false), `/v1/host/sponsorships/{guest}/charge` refuses explicitly with HTTP `402` and surfaces three zero-lock-in options:

1. **`byok`**: Guest adds their own provider API key (`POST /v1/host/sponsorships/{guest}/byok`), bypassing the sponsor cap immediately while staying co-hosted.
2. **`reimburse_sponsor`**: Sponsor raises `monthly_limit_usd` directly between the two humans (no platform cut).
3. **`export_self_host`**: Guest downloads their 1-click `.tar.gz` bundle (`POST /v1/host/people/{guest}/export-bundle`) and moves to their own server or another host with full Witness continuity.
