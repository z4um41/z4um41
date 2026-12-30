Approved: Owner, 2026-12-12, PR #9

# The held record is called 3d

## Why

The records that prove where a person was are kept by companies. Here the person keeps them. "Held History" names the storage and not that.

3d reads aloud as *ed* (עֵד), Hebrew for witness, and as three dimensions: it traces one body in space over time.

Its claim is small: this is what was recorded, as it was recorded, at that time.

## What changes

1. Documentation, interface text and docstrings say 3d in place of "Held History" and "Held History Witness".
2. The README gains a short section, "Why 3d".
3. The `witness/` package, CLI, tables and API paths keep their names.
4. Earlier change proposals and applied migrations are records and are not edited.

## Open questions

- The repository description on GitHub still says "verifiable Held History".
- `docs/BUILD_PLAN.md` names a "held-history room"; whether it is renamed is not decided here.
