"""Inside tool proposals, grants and revocations in a being's store (#97), over a connection as <being>_owner.

A proposal is an exact envelope (installation, being, inside, tool, definition digest, purpose, expiry or explicitly
none); its id is the envelope's SHA-256 and it authorizes nothing. The owner grants a proposal by its id and may
revoke a grant; each is a receipt keyed by the owner command's operation, so a replay returns it.
"""
from __future__ import annotations

# Active for this installation only: a grant counts only if its proposal is for the trusted installation, this being
# and the inside, whatever digest was supplied.
ACTIVE_SQL = ("SELECT g.id AS grant_id, g.tool, g.definition_sha256, g.proposal_id, g.expires_at "
              "FROM being.tool_grants g JOIN being.tool_proposals p ON p.id = g.proposal_id "
              "WHERE g.revoked_at IS NULL AND (g.expires_at IS NULL OR g.expires_at > clock_timestamp()) "
              "AND p.installation = $1 AND p.being = $2 AND p.side = 'inside' ORDER BY g.id")


def _plain(row) -> dict:
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in dict(row).items()}


async def propose(conn, *, installation: str, tool: str, definition_sha256: str, purpose: str,
                  expires_in_s, proposed_by: str) -> str:
    """expires_in_s is a positive int, or None only to ask explicitly for no expiry."""
    if expires_in_s is not None and (type(expires_in_s) is not int or expires_in_s <= 0):
        raise ValueError("expires_in_s is a positive number of seconds, or None for explicitly no expiry")
    return await conn.fetchval("SELECT being.propose_tool($1, 'inside', $2, $3, $4, $5, $6, $7)", installation, tool,
                               definition_sha256, purpose, expires_in_s, expires_in_s is None, proposed_by)


async def grant(conn, *, installation: str, proposal: str, operation: str, actor: str, surface: str,
                reason: str) -> dict:
    """`installation` is the trusted one (the owner binding's), never the proposal's own claim."""
    return _plain(await conn.fetchrow("SELECT * FROM being.owner_grant($1, $2, $3, $4, $5, $6)", installation,
                                      proposal, operation, actor, surface, reason))


async def revoke(conn, *, grant_id: int, operation: str, actor: str, surface: str, reason: str) -> dict:
    return _plain(await conn.fetchrow("SELECT * FROM being.owner_revoke($1, $2, $3, $4, $5)", grant_id, operation,
                                      actor, surface, reason))


async def active(conn, *, installation: str, being: str) -> list[dict]:
    """What the inside may use now: unexpired, unrevoked grants for this installation and being, in one statement."""
    return [_plain(r) for r in await conn.fetch(ACTIVE_SQL, installation, being)]


async def inspect(conn, *, installation: str, being: str) -> dict:
    proposals = [_plain(r) for r in await conn.fetch("SELECT * FROM being.tool_proposals ORDER BY proposed_at")]
    grants = [_plain(r) for r in await conn.fetch("SELECT * FROM being.tool_grants ORDER BY id")]
    return {"proposals": proposals, "grants": grants,
            "active": await active(conn, installation=installation, being=being)}
