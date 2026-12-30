Approved: Owner, 2026-12-11, initial public release (45ad829)

# OpenSpec Proposal: Phone-to-Phone Hosted Onboarding (Milestone 2)

## Status
Implemented and verified in Milestone 2 on branch `unified-open-zaum`.

## Delivered Architecture
1. **Hard Per-Person Isolation (`host/provisioner.py`, `host/store.py`)**:
   - Dedicated DB pair (`synapse_<person_id>`, `zaum_<person_id>`), dedicated DB roles (`synapse_<person_id>`, `zaum_api_<person_id>`), dedicated Ed25519/custody/Synapse/owner credentials, and dedicated Docker bridge network & host ports per person.
2. **Handoff & Live Transfer (`outsides/face/handoff.py`, `host/onboarding.py`, `host/app.py`)**:
   - Standalone Face instances without `ZAUM_HOST_CONTROL_URL` keep `StandaloneHandoff` (HTTP `501`).
   - Hosted Face instances automatically wire `HostControlPlaneHandoff` (`ZAUM_HOST_CONTROL_URL` + `ZAUM_HOST_ADMIN_TOKEN`), calling `POST /v1/host/onboarding/sessions` over HTTP while keeping `outsides/` free of `host.*` imports.
   - Returns personalized isolation greeting, Twilio `<Connect><Stream>` TwiML transfer webhook, single-use SHA-256-hashed `onboarding_token` (`POST /v1/host/onboarding/sessions/{id}/claim` rotates `owner-token` with `Cache-Control: no-store` and refuses bad/expired/replayed tokens with `403`/`410`/`409`), and 1-click `.tar.gz` self-host export (`POST /v1/host/people/{id}/export-bundle`).
3. **Cloud Portability**:
   - `deploy/gcp/` and `deploy/aws/` Terraform skeletons mirroring the isolated container host topology.
