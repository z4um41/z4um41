"""An owner-set observation; never a funding limit."""
from apis.model import envelope
from .problems import Failure


async def set_amount(conn, envelope_id, amount):
    async with conn.transaction():
        row = await conn.fetchrow(
            "UPDATE models.envelopes SET notice_usd=$2 WHERE id=$1 AND state='open' "
            "AND ends_at>clock_timestamp() RETURNING id", envelope_id, amount)
        if row is None:
            raise Failure(409, 'funding-notice', 'The named envelope is not open and unexpired')
        return await envelope.inspect(conn)


# The fixed wire contract contains no actor, request, provider or other content.
PREFIX = 'zaum.envelope_notice '


def line(row):
    import json
    return PREFIX + json.dumps({
        'envelope_id': row['envelope_id'],
        'notice_usd': format(row['notice_usd'], '.6f'),
        'spend_usd': format(row['spend_usd'], '.6f')}, separators=(',', ':'))


def emit(message):
    import sys
    print(message, file=sys.stderr, flush=True)


async def emit_one(conn, send=emit):
    """Record after emission: an interrupted commit may replay the same logical notice."""
    import asyncio
    async with conn.transaction():
        # Only competing emitters use this lock; funding never takes it.
        if not await conn.fetchval(
                "SELECT pg_try_advisory_xact_lock(hashtext('zaum.envelope_notice_delivery'))"):
            return False
        row = await conn.fetchrow("""
            SELECT n.* FROM models.envelope_notices n
            WHERE NOT EXISTS (SELECT FROM models.envelope_notice_deliveries d
                WHERE (d.envelope_id,d.notice_usd)=(n.envelope_id,n.notice_usd))
            ORDER BY n.created_at,n.envelope_id,n.notice_usd LIMIT 1
        """)
        if row is None:
            return False
        await asyncio.to_thread(send, line(row))
        await conn.execute(
            "INSERT INTO models.envelope_notice_deliveries(envelope_id,notice_usd) VALUES ($1,$2)",
            row['envelope_id'], row['notice_usd'])
    return True


def settings(value):
    import math
    if (not isinstance(value, dict) or set(value) != {'poll_seconds', 'retry_seconds', 'timeout_s'}
            or any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in value.values())):
        raise ValueError('funding_notices requires positive poll_seconds, retry_seconds and timeout_s')
    return value


async def run(dsn, config):
    """Independent connection and task: delivery failures never gate funding requests."""
    import asyncio
    import asyncpg
    from .problems import event
    while True:
        conn = None
        try:
            conn = await asyncpg.connect(dsn, timeout=config['timeout_s'], command_timeout=config['timeout_s'])
            while True:
                if not await emit_one(conn):
                    await asyncio.sleep(config['poll_seconds'])
        except asyncio.CancelledError:
            raise
        except Exception as error:
            event('envelope-notice-delivery-failed:' + type(error).__name__, status=503)
        finally:
            if conn is not None:
                conn.terminate()
        await asyncio.sleep(config['retry_seconds'])
