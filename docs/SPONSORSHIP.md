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

## Sponsor Portal

The Host Control Plane serves a zero-dependency Sponsor Portal (`host/portal.py`) enforcing the `Sponsor ≠ Owner` boundary:

- `GET /portal/sponsor/{sponsor_id}`: Minimalist HTML dashboard displaying only aggregate totals, per-guest allowlisted meter fields (`guest_person_id`, `status`, `monthly_limit_usd`, `spent_usd`, `remaining_usd`, `local_models_only`, `byok_enabled`), and interactive instructions for the three zero-lock-in upgrade paths (`byok`, `reimburse_sponsor`, `export_self_host`).
- `GET /portal/sponsor/{sponsor_id}/summary`: Allowlisted JSON summary with `Cache-Control: no-store`.
- Neither endpoint ever exposes Matrix rooms, memory, custody credentials, witness logs, or `owner-token`.
