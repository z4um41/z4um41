# Reference dialogue stop records

Owned inside and Skywatch reference outside instances pass a persistent stop path
to the Matrix dialogue adapter: their configured `self_file`, with its suffix
replaced by `.dialogue-stop.json`. This is separate from editable self-description.
The first authorization denial records the Matrix account, room, UTC time and
reason. It does not copy the rejected message body. Publication uses an atomic
link with file and directory synchronization; subsequent failures preserve the
first record. A record for another identity or room fails explicitly.

A stop prevents the reference side's inference and tool dispatch. The inside
worker, Matrix intake and scheduler wait without repeatedly claiming work while
the stop remains. An already-claimed turn records its failure and returns its work
for retry. A refused invocation does not acquire a completed-tool receipt. The
outside component rejects resumed work before its specialty tools can run.

Restart and repaired membership do not clear the stop. Lifecycle's independently
authenticated owner recovery must inspect the record, repair/re-authorize the
relationship and explicitly clear it. `lifecycle.dialogue_stop` now supplies the
inspect/clear/history helper. Clear requires the configured owner's sender, a
reason, and the exact four-field inspected record (room, account, time, reason).
The [owner command surface](archive/OWNER_CONTROL.md) now binds the installation owner
and parses authenticated Matrix events or explicit host invocations. Its Matrix
runtime listener is still pending; callers must not treat an arbitrary sender
argument as proof of identity. There is no model tool or
automatic recovery. Inspection requires no inference.

Recovery attempts are archived before unlinking the stop. A crash between those
steps may leave an attempt in history while the side remains stopped; inspect the
current stop to establish its state. A stale or different-side record cannot clear
the current stop. Repairing membership and clearing remain separate operations.

This is a guard in the owned implementations. An independent outside could alter
its own program or files; these local records are not an enforcement claim over a
black box. Matrix/lifecycle authority and service-side grants remain required.

Admitted non-peer observers (including the owner when listed in `allowed_members`)
may post inspection notes without stopping the dialogue. Their messages remain
Matrix history but do not enqueue peer-dialogue work or prove an authorization.
An owner instruction requiring an action uses the owner's authenticated control
path or an ordinary conversation with the inside. A message from an unapproved
sender still records a stop, as does unauthorized room membership. Ignoring an
observer event does not discard later peer events in the same sync batch.

Each dialogue authorization check fetches the current members of its one private
room through Matrix's `joined_members` endpoint. It neither caches membership nor
lists unrelated rooms. HTTP 403 records an authorization stop; transport and
server failures propagate without being described as proven revocations. Both
peer membership and the allowed-member set are checked on every successful read.
See the [Matrix endpoint contract](https://spec.matrix.org/latest/client-server-api/#get_matrixclientv3roomsroomidjoined_members).
