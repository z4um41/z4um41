# Design

`zaum-compose-boot.service` requires the provisioner before the API's socket bind
can start. The boot helper starts only the recorded SPIRE server, agent and API
containers without building, pulling or replacing them. Bounded probes establish
host sockets, tailnet address, homeserver, SPIRE issuance and API readiness.
Prime's existing consumers require successful completion of this oneshot.

`zaum-children reconcile` is root-only and runs after API readiness at boot and
after API release/unit health in the deploy wrapper, before completion and e2e.
It reads `api.child_processes`, births and beings through local PostgreSQL peer
authentication. Every `always` child must have matching private provisioner job,
Compose file and container identity. Missing or inconsistent records fail visibly.
The operation reads no inside token and creates no accounts or credentials.

`job.json` records `desired_state` and timestamped intent history. New births
record running. `set-state stopped --reason ...` persists intent before stopping;
`set-state running` only records permission for the next explicit reconciliation.
Old jobs without intent require a root decision before any child starts. The API
cannot change this field through the provisioner socket. A raw Docker stop is not
a durable deliberate stop; the documented root command is. A later freeze can
use this field without guessing from process state.

Reconciliation preflights all selected records, skips stopped children (stopping
one if necessary to converge on recorded intent), then recreates each running
child with its own UID, secret mount and `restart: no` on the actual healthy API
container's image tag and ID. This also replaces a process that might exit late
from a broken API connection. An unchanged API release can retain an older tag;
use the running container, not the newest export. Record the resulting process
in the provisioner job and `api.child_processes`. Check that the container is
running on the expected image; deploy e2e checks its actual turn.

The root command holds the deployment lock; the wrapper passes its existing lock
FD. A per-child file lock serializes it with provisioner birth/replay, so stale
job writes cannot undo a stop. Failed starts fail the boot/deploy, with no retry
path or image substitution. The operation exits; subsequent crashes stay down.

No database migration is required. Installation updates the root provisioner,
deploy wrapper and boot unit and explicitly initializes existing job intents.
The README distinguishes disposable Docker evidence from a real reboot, SPIRE,
API, and child-turn acceptance, which Claude performs after review.

## Architecture check at cd8095a (#257)

This is host process startup, not Prime's managing outside. Recorded stopped
intent prevents boot/deploy restart; it is not the architecture's freeze, which
also denies funding. No delete or memory access is added, and no being is given
a managing grant. Each child keeps its own process and identity. Inside response
semantics are unchanged. Prime's outside/face split and per-being budget division
are not implemented or represented as live by this change.
