Approved: Owner, 2026-12-02, chat

# Start installed services at boot and children at release boundaries

Owner approved building boot startup ("Approve"). Claude's follow-up requires
recorded `always` children to start after the provisioner and API at boot, and
on the running API image after each deploy. A crash at another time stays down.

A root oneshot starts the existing SPIRE and API containers in order after their
host dependencies. It then uses the same root-only child operation as deployment:
read the child registry and provisioner records, check identity boundaries, and
recreate children whose recorded intent is running from their recorded Compose
files on the healthy API's current image. Tokens and accounts do not change.

The provisioner records running intent at birth. An operator records a deliberate
stop before stopping the child; boot and deploy leave it stopped. Existing records
without intent require an explicit operator decision, never an inference from
Docker state. This supplies the state a later freeze can use, not a freeze API.

Keep `restart: no`. No supervisor, shared runner, new API caller, grant, migration
or architecture change. Root install instructions and reboot evidence remain
release work; this implementation does not touch the host.
