## 1. State in the commit

- [ ] 1.1 Code leaf: SHA-256 over the repository contents, salted
- [ ] 1.2 Settings leaf, including each side's decision setting
- [ ] 1.3 One root per database table, salted, with two-step disclosure

## 2. Storage

- [ ] 2.1 Store committed bytes and salts unchanged; an edit is a new entry that names the old one
- [ ] 2.2 Record time, place and other small facts as separate entries
- [ ] 2.3 Keep rules per kind of data; only the owner loosens one; letting go removes data and salt

## 3. Self-check

- [ ] 3.1 Verify a memory entry against its commit before use
- [ ] 3.2 Scheduled verification of all kept entries; failures reported to the owner

## 4. Models

- [ ] 4.1 Keep memory as text with event identifiers; rebuild vectors from it
- [ ] 4.2 Per-side decision setting: a model from any provider, or a function

## 5. Signatures

- [ ] 5.1 Second signature on commits; verifier requires both after the change
