Approved: Owner, 2026-12-13, PR #15

# The record covers the whole install, and the install checks itself against it

## Why

3d commits events as they happen: outside receipts, device observations, sign-in evidence. It does not yet commit what the install was at that moment: its code, its settings, and everything in its databases. Without that, you can show what was recorded but not what was running, and the install has no way to tell whether its own memory changed after the fact.

A stamp proves the past only for data you still hold, byte for byte. So the record also needs rules for how entries are stored, which ones are kept, and how the install confirms them before it relies on them.

```
 code      settings      each table      events
   │           │              │             │
   ▼           ▼              ▼             ▼
 root        root           root         leaves        each one salted
   └───────────┴──────┬───────┴─────────────┘
                      ▼
               one commit root  ──►  public timestamp
                      ▲
                      │  re-hash and compare
          the install, before it relies on a memory
```

## What changes

1. **A commit covers the whole install.** The root of any body of data can be a leaf. Each commit includes one leaf for the code, one for the settings and model choices, and one per database table. Each is salted like any other leaf, so a publicly known value, such as a code revision, can't be confirmed by guessing. Showing one row takes two steps: the row to its table's root, and that root to the commit.
2. **A committed entry never changes.** An edit is a new entry that names the one it replaces. The install stores the exact bytes that were hashed, with their salt, and never rebuilds them from something else.
3. **Small facts are their own entries.** When the install records something large, such as a photo, it also records the small facts it carries, such as time and place, as separate entries. You can then let the large item go and keep the facts. This happens at recording time, because nothing can be committed for a past date.
4. **The assistant decides what is kept.** Prime sets a keep rule for each kind of data, and the rules start conservative. Only you loosen one. Letting an entry go removes its data and salt. Its hash stays in the tree, so every other entry still verifies.
5. **The install checks its own memory.** Before it relies on a remembered entry, and on a schedule, the install re-hashes the entry and compares it with the commit that covers it. An entry that fails is reported and not used.
6. **Memory belongs to no model.** Memory is kept as text with the event it came from. Vectors and anything else a model derived can be rebuilt from that text. You can replace the model behind one side without losing the past. Stored vectors are protected like the text they came from.
7. **Each side names what decides for it.** A side, inside or outside, runs a model from any provider or a function. A function is code or a call that returns a deterministic result. The setting is per side, and nothing else in the loop depends on which it is.
8. **Each commit carries a second signature.** A commit is signed with Ed25519 and with a signature scheme designed to resist quantum attack. A verifier requires both on commits made after this change. Earlier commits verify as before, because their timestamp shows the signature existed before it could be forged.

## What does not change

The claim stays the same: this is what was recorded, as it was recorded, by that time. Leaves stay salted, slots stay a fixed size, and timestamps stay on OpenTimestamps. The public stamp still reveals nothing about what it covers.

## Resolved decisions

- **Commit cadence & large-table cost:** Incremental Merkle roots partitioned by epoch/day (`O(log N)` dirty-leaf recomputation) committed on the OpenTimestamps cadence (hourly + immediately on code or settings change).
- **Post-quantum second signature & mobile hardware:** **ML-DSA-65 (FIPS 204)** paired with Ed25519 on server/`3d` commits. Phone `soma` observations remain Ed25519-signed and are dual-signed (Ed25519 + ML-DSA-65) in the `3d` batch commit until mobile hardware supports ML-DSA natively.
- **Storage encryption key recovery:** **Shamir threshold shares (default 2-of-3)**: one paper recovery card/passphrase, one encrypted password-manager/device share, and one optional trusted-contact/Sponsor share — zero host plaintext custody or single point of loss.
- **Starting keep rules per data kind:** **Keep indefinitely** for text/dialogue, extracted small-fact entries, receipts, and `3d` Merkle hashes; **rolling 90-day (or size-capped) retention** for heavy raw media/audio blobs (retaining their small-fact entries and Merkle hashes indefinitely).
