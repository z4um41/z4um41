"""The owner's view and cancellation of a being's scheduled messages (#97), on its store as <being>_owner
(beings/<being>/db/013_owner_schedules.sql). No model is involved."""
from __future__ import annotations


class Refused(PermissionError):
    pass


def _row(r) -> dict:
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in dict(r).items()}


async def inspect(store, limit: int = 100) -> list[dict]:
    """Every scheduled message, newest first, with its cancellation receipt if it has one."""
    return [_row(r) for r in await store.fetch(
        "SELECT s.id, s.text, s.room_id, s.first_at, s.every_s, s.next_at, s.sent_count, s.last_sent_at, "
        "s.cancelled_at, s.why, c.operation AS cancelled_by_operation, c.actor AS cancelled_by "
        "FROM being.schedule s LEFT JOIN being.schedule_cancellations c ON c.schedule_id = s.id "
        "ORDER BY s.id DESC LIMIT $1", limit)]


async def cancel(store, *, schedule_id: int, operation: str, actor: str, surface: str, reason: str) -> dict:
    """Cancels one scheduled message with a receipt. The same command again returns the receipt; a changed one
    under the same operation is refused."""
    for name, value in (("operation", operation), ("actor", actor), ("surface", surface), ("reason", reason)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"a cancellation names its {name}")
    async with store.transaction():
        await store.execute("SELECT pg_advisory_xact_lock(hashtext('being.schedule_cancel:' || $1))", operation)
        saved = await store.fetchrow("SELECT * FROM being.schedule_cancellations WHERE operation = $1", operation)
        if saved is not None:
            if (saved["schedule_id"], saved["actor"], saved["surface"], saved["reason"]) != (
                    schedule_id, actor, surface, reason):
                raise Refused(f"operation {operation} already recorded a different cancellation")
            return {**_row(saved), "replayed": True}
        row = await store.fetchrow("SELECT id, cancelled_at FROM being.schedule WHERE id = $1 FOR UPDATE",
                                   schedule_id)
        if row is None:
            raise Refused(f"there is no scheduled message {schedule_id}")
        if row["cancelled_at"] is not None:
            raise Refused(f"scheduled message {schedule_id} is already cancelled")
        receipt = await store.fetchrow(
            "INSERT INTO being.schedule_cancellations (operation, schedule_id, actor, surface, reason) "
            "VALUES ($1, $2, $3, $4, $5) RETURNING *", operation, schedule_id, actor, surface, reason)
        await store.execute("UPDATE being.schedule SET cancelled_at = $2, why = $3 WHERE id = $1", schedule_id,
                            receipt["cancelled_at"], f"owner: {reason}")
        return _row(receipt)
