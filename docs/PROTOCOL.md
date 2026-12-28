# ZAUM Witness Protocol (`zaum.witness/v1`)

`zaum.witness/v1` is a minimal, language-agnostic protocol for recording, timestamping, and selectively disclosing private events without exposing raw data, vaults, or vendor histories.

Any system—assistant, mobile app, server, or CLI in any language—can emit leaves, hold private files wherever the user chooses, and verify a single disclosed leaf completely offline.

> **Why Bitcoin?** `zaum.witness/v1` does not use Bitcoin as a currency or store personal data on-chain. It uses the chain solely as a neutral, distributed **public clock**—borrowing its physical ordering in time via compact aggregated Merkle roots (`.ots`) so no single company, lab, or state can silently rewrite history.

## 1. The Line: Protocol vs. Implementation

| Frozen (Protocol) | Free (Implementation) |
|---|---|
| Canonical JSON byte rule | Programming language & runtime |
| `SHA-256`, `Ed25519`, salted Merkle tree, `.ots` | Where private files live (Obsidian vault, disk, SQLite, Postgres, S3) |
| Minimal open leaf envelope | Capture UX (voice, phone app, email watcher, browser, CLI) |
| Self-contained disclosure bundle format | Local indexing & search (REST API, SQLite, Markdown frontmatter) |
| Offline verification algorithm & conformance vectors | Policies, cadences, and tunables |

## 2. Canonical Bytes

All hashes and signatures operate on deterministic UTF-8 bytes (`canonical_json`):

- Sort object keys lexicographically by Unicode code point.
- Emit no whitespace outside strings (separators `,` and `:`).
- Preserve UTF-8 characters directly (do not ASCII-escape).

In Python: `json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))`.

## 3. Cryptographic Primitives

All digests are lowercase 64-character hexadecimal `SHA-256` strings.

- **Salted leaf hash:** `sha256_hex(f"{salt_hex}:{canonical_json(entry)}")`
- **Merkle node hash:** `sha256_hex(f"node:{left_hex}:{right_hex}")`
- **MMR peak merge (commit chain):** `sha256_hex(f"mmr:{prev_hex}:{cur_hex}")`
- **Commit hash:** `sha256_hex(canonical_json(commit_body))`
- **Witness signature:** `Ed25519` over `canonical_json(commit_body)` encoded as UTF-8, base64-encoded (`signature_b64`).
- **External anchor (optional):** Standard OpenTimestamps (`.ots`) proof over `commit_hash` anchored to Bitcoin.

Odd levels in a Merkle tree pad deterministically by duplicating the last hash on that level.

## 4. Open Leaf Envelope

Every leaf `entry` is a JSON object with:

- `id` (string, required): Unique identifier within its `kind`.
- `kind` (string, required): Open lowercase type string (never a closed enum).
- Timestamp (UTC ISO-8601 string, recommended: `captured_at`, `occurred_at`, or `recorded_at`).
- Open payload fields. **Never** put raw secrets, OTPs, passwords, card/PIN/passport numbers, or raw media bytes in an entry—commit only lowercase 64-hex `SHA-256` digests and redacted metadata.

Common conventions (non-exhaustive; implementations may define new types):

| `kind` | Typical use |
|---|---|
| `auth_validation` | Digital login/MFA/OAuth/identity relay receipt (`id.me`, Google, GitHub, POTS) |
| `auth_mail_judgment` | Redacted classification of inbound OTP/login/security mail (`secret_sha256` only) |
| `identity_artifact` | Physical/documentary digest (`passport`, `passport_stamp`, `drivers_license`, `card_activation`, `mail_credential`, `selfie_with_document`) with `media_sha256`, optional `credential_digest`, `linked_observation_hash`, and `linked_artifact_ids` |
| `soma_observation` | Hardware-signed phone/coupling/environment observation (`body.device_signature_b64`) |
| `zone_attestation` | Derived minimal claim proving presence/continuity in a timespace zone without disclosing raw coordinates |
| `memory_provenance` | Digest binding a private vault/memory note (`content_sha256`) to a commit |
| `checkpoint_saved` / `checkpoint_restored` | Append-only record of local state branch/rewind events |

## 5. Single-Leaf Disclosure Bundle

A disclosure bundle is one standalone JSON object containing:

- `version` (string/int)
- `entry` (object): The single disclosed leaf
- `salt` (string): Hex salt used for this leaf
- `slot_index` (int): Zero-based index inside `commit_body.slots`
- `tree_path` (list of `{"side": "left" | "right", "hash": "<hex64>"}`): Sibling path to `commit_body.merkle_root`
- `commit_hash` (string): `sha256_hex(canonical_json(commit_body))`
- `commit_body` (object): Contains `seq`, `prev_commit`, `timestamp_utc`, `slots`, `merkle_root`
- `signature_b64` (string): Base64 Ed25519 signature over `canonical_json(commit_body)`
- `witness_pubkey_pem` (string): PEM-encoded Ed25519 public key
- `ots_proofs` (list, optional): OpenTimestamps proofs anchored to `commit_hash`

## 6. Offline Verification Algorithm

A conforming verifier requires zero network access, zero database, and zero vendor SDK:

1. Compute `canon = canonical_json(commit_body)` and assert `sha256_hex(canon) == commit_hash`.
2. Verify `Ed25519(witness_pubkey_pem, signature_b64, utf8(canon))`.
3. Assert `0 <= slot_index < len(commit_body.slots)`.
4. Compute `leaf = sha256_hex(f"{salt}:{canonical_json(entry)}")` and assert `commit_body.slots[slot_index] == leaf`.
5. Fold `tree_path` from `leaf` using `sha256_hex("node:left:right")` and assert the result equals `commit_body.merkle_root`.
6. If `entry.kind == "soma_observation"`, verify `entry.body.device_signature_b64`. If `ots_proofs` are present (or required), verify each proof against `commit_hash`.

## 7. Conformance Vectors

Any implementation in any language is conformant with `zaum.witness/v1` when it matches the golden fixture at [`tests/vectors/zaum_witness_v1.json`](../tests/vectors/zaum_witness_v1.json):

- Exact `canonical_json` bytes and `sha256_hex` digest
- Exact `leaf_hash` and `merkle_root`
- Valid offline verification of `disclosure_bundle`
- Rejection of any tampered `entry`, `salt`, `tree_path` sibling, or `signature_b64`

## 8. Direct Verification Without Aggregators

Because disclosures come straight from the person's own archive—verified offline against a neutral public clock—verifiers do not need third-party data aggregators or credit bureaus holding shadow profiles. Every verification can log a mutual inquiry receipt, and organizations seeking stronger assurance can compensate the person directly per disclosed leaf while receiving only the minimal pattern or proof required.

## 9. Private Ledgers, Public Disclosures, and Agent Alibi

The simplest use of `zaum.witness/v1` needs no AI at all: publicly timestamping private data in real time.

- **Private ledgers & bookkeeping:** Entries, invoices, logs, and rolling digests commit continuously as salted leaves under a single signed Merkle root anchored to Bitcoin's neutral public clock.
- **Public-records disclosures:** When an audit, filing, or disclosure is required, the holder publishes only the required figures or summary alongside their Merkle paths—proving mathematically that they derive from already-committed books without exposing the rest of the ledger.
- **Agent alibi & self-pinch:** Systems composed of swappable, private, non-rented inference models record each human authentication event, prompt, memory read/write, tool call, and external API action into the same timestamped rollup. That single log supports both **self-pinch** (validating the agent's own memories have not drifted or been altered) and **alibi** (proving what the agent did, when, and why).
