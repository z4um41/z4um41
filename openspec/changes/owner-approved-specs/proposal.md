Approved: Owner, 2026-11-15, chat

## Why

Owner approves concepts, not code. Two records of his intent disagreed: on
2026-11-08 he put the inside/outside dialogue in the being's own store, and
#92's direction of 2026-11-14 put it in Matrix. Nothing showed which one he had
approved, so the makers built and approved a Matrix dialogue he had decided
against. OpenSpec has seventeen open changes and no specs, and no change records
an approval by him.

## What Changes

- `specs/` holds only concepts Owner has approved. A change is approved when
  Owner says so in chat or on GitHub, and the change records who approved it,
  when and where.
- A maker writes no implementation of new or changed system behavior until its
  change is approved. A reviewer checks a pull request against its approved
  change and the specs, and refuses one that contradicts them.
- A conflict between records goes to Owner as a question; neither maker resolves
  it by choosing one record.
- Existing open changes count as unapproved until Owner approves them. The makers
  bring them to him one at a time, starting with what the next release needs.

## Capabilities

### New Capabilities
- `owner-approval`: how concepts become approved and bind implementation.

### Modified Capabilities

None.

## Impact

Workflow only: `openspec/README.md`, `AGENTS.md` and `CLAUDE.md`. No runtime change.
