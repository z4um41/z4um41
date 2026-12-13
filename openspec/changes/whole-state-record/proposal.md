Approved: no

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

## Open questions

- How often to commit the database roots, and what a tree over a large table costs.
- Which second signature scheme, and whether phone hardware can sign observations with it.
- How you recover the key that encrypts your stored copies. Losing it loses every proof.
- The starting keep rule for each kind of data.
