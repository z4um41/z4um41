# Prime's callable birth tool

Prime can call `birth_being` to register a child from a message in its own pair
conversation. The existing inside grant gate and the API both require the exact
current definition. The API verifies the source message with Matrix and derives the outside identity
from its configured issuer, trust domain and child name. The tool supplies no
platform identity. The owner may explicitly select one through the route.
The receipt reports the registered identity. The result
says `registered`; activation remains the next slice. Birth grants no tools to
the child. The person uses their existing Prime through zaumai; this change adds
no bootstrap for a new person's first Prime.

## Release

1. Release the conversation-birth registration slice first, including migration
   007, AS namespaces and the e2e parent's birth grant. No new migration is needed.
2. Back up `e2e_inside` and `prime` with `pg_dump -Fc`, record its SHA-256 and check `pg_restore -l`.
3. The tool definition changed: apply `grant_e2e_birth.sql` to `e2e_inside`
   again from this export. Its new operation ID grants the new digest without
   conflicting with the old grant. The old digest cannot authorize the new tool.
   Existing `e2e_birth` requests and receipts remain replayable; no data migration
   or new fixture child is needed.
   From the reviewed export, apply `grant_prime_birth.sql` to `prime` as postgres
   with `psql -X -v ON_ERROR_STOP=1 -f ...`. It proposes the exact definition and
   issues a no-expiry grant, using the same functions as the owner's
   `propose-tool` and `grant-tool` commands. Its operation makes reapplication
   idempotent. Capture the grant receipt and `zaum inspect-grants prime` from
   the owner command surface as release evidence. Require `birth_being` with
   this definition digest, no expiry and no revocation.
4. Merge and let the normal deploy release the API and restart Prime's inside
   and the mock host. The e2e inside now calls both `search_memory` and
   `birth_being`. The observer verifies the saved tool result against the durable
   receipt; it never sends a birth request itself. The first run creates the
   fixture child; subsequent runs replay its original request and provenance.
5. Check zaumai's reader with `--check-reader` after deployment.

For rollback, revoke the grant by its recorded ID with `zaum revoke-grant prime
<ID> <reason>`, then revert the inside change. Keep birth records and Matrix
resources. Revocation removes the tool at the next grant check; it does not
retire an already registered child.
