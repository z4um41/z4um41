# Release the send limit

After peer review, back up zaum_models with pg_dump, verify its SHA-256 and
pg_restore -l output, then apply api/db/012_send_matrix_limit.sql in a separate
command. It records 16 in existing child snapshots that have no setting; it
preserves any explicit setting. Repository runtime files supply 16 for the
reference insides and e2e inside. Change the setting explicitly to choose another
limit. Missing or invalid values refuse startup.

No grant changes: send_matrix's definition SHA remains
28d4772f4e7d290f9a7a55e032d332c43b9bea07578e11c5f5c9a1da975a7295.
Deploy refreshes the API, intended-running children and Prime. Run the existing
end-to-end acceptance; it includes an explicit send and zero-send child turn.
