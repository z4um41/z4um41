# Retire duplicate Matrix read tools

After review, make four separate pg_dump -Fc backups: prime, e2e_inside, skywatch and zaum_models. Verify their SHA-256 hashes and run pg_restore -l on each. Keep backup and migration commands separate.

Apply `beings/prime/db/018_retire_exact_reads.sql` to prime and e2e_inside, `beings/skywatch/db/018_retire_exact_reads.sql` to skywatch and `api/db/014_retire_exact_reads.sql` to zaum_models, using psql -X -v ON_ERROR_STOP=1 as postgres. These revoke only active read_matrix, search_matrix and read_summary grants, keeping their records. No child snapshot edits or new grants. search_memory's definition is unchanged from #276.

Merge, watch deploy and zaum-e2e-inside-turn: retired tools are absent, exact event and literal reads pass. Pending saved retired calls fail visibly before execution or replacement inference. Completed results remain readable with their existing source checks. No birth-room handoff or homeserver changes.
