"""Explicit limits for owned archive listings and paged text reads."""


class ArchiveReadLimit(ValueError):
    pass


def settings(runtime):
    value = runtime['archive_read_limits']
    if (not isinstance(value, dict) or set(value) != {'statement_timeout_ms', 'page_items', 'metadata_bytes'}
            or any(type(n) is not int or not 1 <= n <= 2147483647 for n in value.values())):
        raise ValueError('archive_read_limits requires positive integer statement_timeout_ms, page_items and metadata_bytes')
    return value


async def deadline(conn, limits):
    # _run owns the transaction: this setting cannot leak into the pooled session.
    await conn.execute("SELECT set_config('statement_timeout', $1, true)", str(limits['statement_timeout_ms']))


def projection(parameter):
    # local_id/kind/sha256 have schema length constraints. Bound variable-size
    # metadata before the driver receives it, including non-JSON strings.
    size = "(octet_length(content_type)::bigint + coalesce(octet_length(object_name), 0) + octet_length(source::text) + octet_length(meta::text))::bigint"
    columns = ', '.join(f'CASE WHEN {size} <= {parameter} THEN {field} END AS {field}'
                        for field in ('content_type', 'object_name', 'source', 'meta'))
    return f'id, local_id, kind, session_id, captured_at, stored_at, bytes, sha256, {columns}, {size} AS metadata_bytes'


def check(rows, limits):
    for row in rows:
        if row['metadata_bytes'] > limits['metadata_bytes']:
            raise ArchiveReadLimit(f"archive item {row['local_id']} exceeds archive_read_limits.metadata_bytes="
                                   f"{limits['metadata_bytes']}; no partial page returned")
