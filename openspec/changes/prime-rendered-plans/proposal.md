Approved: Owner, 2026-11-19, chat ("yes approve them", answering #168 and #166)

# Prime proposes plans the code renders

In the #99 trial (attempt 6), Prime's outside was asked to plan Skywatch's
rebirth and called `propose_plan` with a plan it made up: installation `prime`,
and steps `fetch_reference_code`, `initialize_being`, `configure_being` and
`await_confirmation`. The tool refused it. The tool's schema names only the
plan's top-level keys. The real step vocabulary (`matrix_account`,
`matrix_room`, `being_store`, `side_config`, `self_file`, `memory_grant`,
`owner_binding`, `admit_outside`) and its exact contents come from
`lifecycle.provisioning.being_plan` and a being's committed inside and outside
configs. No model can reproduce those byte for byte, and Owner confirms a
SHA-256 of those bytes.

Give Prime's outside a read-only tool, `render_plan(being, kind)`. It runs
`being_plan` on the being's committed configs at the deployed revision, and
returns the plan, its SHA-256 and the config file hashes it read.
`propose_plan` then takes the SHA-256 of a plan rendered in the same work,
instead of free-form plan JSON. The model chooses which being and kind to
propose and explains the plan to Owner. It never authors plan bytes.

This changes what Prime may propose: only plans the code renders from committed
configs. It does not apply anything, does not change confirmation, and does not
author Skywatch's configs. A maker commits those first, through review.
