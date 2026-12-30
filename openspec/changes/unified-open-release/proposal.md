Approved: Owner, 2026-12-11, initial public release (45ad829)

# OpenSpec Proposal: Unified Open-Source Release (Milestone 1)

## Status
Implemented and verified on branch `unified-open-release` (`unified-open-zaum`).

## Summary
Unifies ZAUM into a clean-room, turnkey open-source personal AI platform in `zaum-open` without host-specific coupling (`primary-host`, `workstation`, hardcoded tailnet IPs, or personal Matrix IDs), delivering:

1. **Core Convergence & Inside-Gate**: Ported `inside-gate` (`api/gate.py`, `inside/gate.py`, `api/db/015_gate_calls.sql`), clean `installation.example.json`, and explicit multi-provider model routing (`openai`, `anthropic`, `google`, `openrouter`, `huggingface`, `chat_hosts`, `transcription_hosts`, `speech_hosts`, `mint_realtime_session`).
2. **Pluggable Identity**: Added `bearer_token` alongside `tailscale` owner auth (`api/auth.py`) and `local_jwt` / `oidc` alongside `spire` outside SVID verification (`api/outside_identity.py`, `api/local_identity.py`).
3. **Outside Custody & Exact-Action Gates**: Encrypted credential custody (`AES-256-GCM` AAD), pair-room `$event_id`-bound action approval workflows, standing grants, `awake`/`asleep` boundary enforcement, and durable dialogue idempotency (`api/custody.py`, `api/db/016_outside_custody.sql`).
4. **Held History Witness & Owner Sovereignty**: Constant-size salted slot Merkle/MMR commits (`witness/`), OTS multi-calendar proofs, offline CLI verifier (`python -m witness.verify`), `api/owner_ops.py` (`api/db/017_owner_sovereignty.sql`) for factory reset (preserving Witness), selective memory edit/hide, and fail-closed verified export/import.
5. **First-Screen Console & Severable Core Outsides**: Interactive Owner Console on `/` & `/v1/console` (`api/ui.py`) and strictly decoupled `outsides/{common,null,prime,google,imap,face}` communicating solely over Zaum API HTTP, runnable via `scripts/bootstrap.py` and `compose.yaml`.
