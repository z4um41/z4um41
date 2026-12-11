"""Provisioning beings through one lifecycle path (#97): Prime first, then any being's birth or rebirth.

A plan is an exact JSON document (kind, installation, being, role, ordered steps); its id is the SHA-256 of its
canonical form, so any change is a different plan. The owner confirms a plan by that id; nothing else authorizes
applying it, and Prime's own claims never do. apply carries out the confirmed plan's steps in order through a
Provider, recording one receipt per step: a crash at any step resumes from the last receipt with no repeated
effect, and a second apply of a finished plan changes nothing. One Prime per installation is enforced when the
bootstrap starts, before any effect.

The Provider does the actual work (Matrix accounts and rooms, the being's store, keys, side configuration, owner
binding entries, allowances, memory and tool grants). Offline tests use a fake; nothing here touches a real system.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Protocol

KINDS = {"bootstrap_prime": "prime", "rebirth": "being"}


class Refused(PermissionError):
    pass


class Provider(Protocol):
    def apply(self, step: dict, *, operation: str) -> dict:
        """Carries out one step and returns its receipt, idempotently by `operation` (installation, plan and step):
        the same operation again returns its first receipt without a second effect."""


def canonical(plan: dict) -> str:
    return json.dumps(plan, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def plan_sha256(plan: dict) -> str:
    return hashlib.sha256(canonical(plan).encode("utf-8")).hexdigest()


def validate(plan: dict) -> None:
    if not isinstance(plan, dict) or set(plan) != {"kind", "installation", "being", "role", "steps"}:
        raise ValueError("a plan has exactly kind, installation, being, role and steps")
    if plan["kind"] not in KINDS or KINDS[plan["kind"]] != plan["role"]:
        raise ValueError("kind is bootstrap_prime (role prime) or rebirth (role being)")
    steps = plan["steps"]
    if not isinstance(steps, list) or not steps:
        raise ValueError("a plan has at least one step")
    keys = [s.get("key") if isinstance(s, dict) else None for s in steps]
    if any(not isinstance(k, str) or not k for k in keys) or len(set(keys)) != len(keys):
        raise ValueError("each step has a unique, nonempty key")
    gates = [s for s in steps if s["key"].startswith("outside-admission:")]
    # Every being's outside needs the owner's trust decision on observed evidence. Prime is the one exception: its
    # outside is created by the owner's own bootstrap, not admitted from elsewhere.
    if plan["role"] == "being" and len(gates) != 1:
        raise ValueError("a being's plan has exactly one outside-admission step naming the evidence it relies on")
    if plan["role"] == "prime" and gates:
        raise ValueError("Prime's bootstrap creates its own outside; it has no outside-admission step")
    for step in steps:
        if step["key"].startswith("outside-admission:"):
            if step["key"] != f"outside-admission:{plan['being']}" or not re.fullmatch(
                    r"[0-9a-f]{64}", str(step.get("evidence_sha256", ""))):
                raise ValueError("an outside-admission step is keyed by the plan's being and names its evidence_sha256")


async def propose(conn, plan: dict, proposed_by: str) -> str:
    validate(plan)
    sha = plan_sha256(plan)
    await conn.execute("INSERT INTO lifecycle.plans (sha256, plan, kind, installation, being, role, proposed_by) "
                       "VALUES ($1, $2::jsonb, $3, $4, $5, $6, $7) ON CONFLICT (sha256) DO NOTHING",
                       sha, canonical(plan), plan["kind"], plan["installation"], plan["being"], plan["role"],
                       proposed_by)
    return sha


async def confirm(conn, *, plan_sha256: str, installation: str, operation: str, actor: str, surface: str,
                  reason: str) -> dict:
    """The owner's confirmation of the exact plan named, for the trusted installation. The same command again
    returns it; a changed command under the same operation is refused."""
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext('lifecycle.confirm:' || $1))", operation)
        plan = await conn.fetchrow("SELECT * FROM lifecycle.plans WHERE sha256 = $1", plan_sha256)
        if plan is None:
            raise Refused(f"there is no plan {plan_sha256}; the owner confirms an exact proposed plan")
        if plan["installation"] != installation:
            raise Refused(f"plan {plan_sha256} is for installation {plan['installation']}, not {installation}")
        saved = await conn.fetchrow("SELECT * FROM lifecycle.confirmations WHERE operation = $1", operation)
        if saved is not None:
            if (saved["plan_sha256"], saved["actor"], saved["surface"], saved["reason"]) != (
                    plan_sha256, actor, surface, reason):
                raise Refused(f"operation {operation} already confirmed a different command")
            return dict(saved)
        existing = await conn.fetchval("SELECT operation FROM lifecycle.confirmations WHERE plan_sha256 = $1",
                                       plan_sha256)
        if existing is not None:
            raise Refused(f"plan {plan_sha256} is already confirmed by operation {existing}; replay that command")
        if await conn.fetchval("SELECT 1 FROM lifecycle.supersessions WHERE operation = $1", operation):
            raise Refused(f"operation {operation} is already a supersession command")
        return dict(await conn.fetchrow(
            "INSERT INTO lifecycle.confirmations (plan_sha256, operation, actor, surface, reason) "
            "VALUES ($1, $2, $3, $4, $5) RETURNING *", plan_sha256, operation, actor, surface, reason))


async def supersede(conn, *, operation_id: int, installation: str, operation: str, actor: str, surface: str,
                    reason: str) -> dict:
    """The owner retires an unfinished operation so a newer plan for the same being may proceed. A superseded
    operation never applies another step, whoever retries it. The command is kept whole; the same command again
    returns it, and a changed one under the same identity is refused."""
    for name, value in (("operation", operation), ("actor", actor), ("surface", surface), ("reason", reason)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"a supersession names its {name}")
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext('lifecycle.confirm:' || $1))", operation)
        op = await conn.fetchrow("SELECT o.*, p.installation, p.being FROM lifecycle.operations o "
                                 "JOIN lifecycle.plans p ON p.sha256 = o.plan_sha256 WHERE o.id = $1 FOR UPDATE OF o",
                                 operation_id)
        if op is None or op["installation"] != installation:
            raise Refused(f"there is no operation {operation_id} in installation {installation}")
        saved = await conn.fetchrow("SELECT * FROM lifecycle.supersessions WHERE operation = $1", operation)
        if saved is not None:
            if (saved["operation_id"], saved["actor"], saved["surface"], saved["reason"]) != (
                    operation_id, actor, surface, reason):
                raise Refused(f"operation {operation} already recorded a different supersession")
            return dict(saved)
        if await conn.fetchval("SELECT 1 FROM lifecycle.confirmations WHERE operation = $1", operation):
            raise Refused(f"operation {operation} is already a confirmation command")
        if op["state"] != "applying":
            raise Refused(f"operation {operation_id} is {op['state']}; only an unfinished one is superseded")
        if not await conn.fetchval("SELECT pg_try_advisory_xact_lock(hashtext($1))",
                                   f"lifecycle.apply:{installation}:{op['being']}"):
            raise Refused(f"operation {operation_id} is applying right now; supersede it after it stops")
        await conn.execute("UPDATE lifecycle.operations SET state = 'superseded', finished_at = clock_timestamp(), "
                           "superseded_by_operation = $2 WHERE id = $1", operation_id, operation)
        return dict(await conn.fetchrow(
            "INSERT INTO lifecycle.supersessions (operation, operation_id, actor, surface, reason) "
            "VALUES ($1, $2, $3, $4, $5) RETURNING *", operation, operation_id, actor, surface, reason))


async def apply(conn, plan_sha256: str, provider) -> dict:
    """Carries out a confirmed plan; resumes from its receipts; a finished plan is returned unchanged. One apply
    per being at a time, across plans: a concurrent one is refused rather than running alongside."""
    plan_row = await conn.fetchrow("SELECT installation, being FROM lifecycle.plans WHERE sha256 = $1", plan_sha256)
    if plan_row is None:
        raise Refused(f"there is no plan {plan_sha256}")
    lock = f"lifecycle.apply:{plan_row['installation']}:{plan_row['being']}"
    if not await conn.fetchval("SELECT pg_try_advisory_lock(hashtext($1))", lock):
        raise Refused(f"{plan_row['being']} is being provisioned right now; retry after it finishes")
    try:
        return await _apply(conn, plan_sha256, provider)
    finally:
        await conn.execute("SELECT pg_advisory_unlock(hashtext($1))", lock)


async def _authorized(conn, op_id: int, plan: dict) -> None:
    """Rechecked before every step: this operation is still the being's current one and not superseded."""
    row = await conn.fetchrow("SELECT o.state, b.operation_id FROM lifecycle.operations o LEFT JOIN lifecycle.beings b "
                              "ON b.installation = $2 AND b.being = $3 WHERE o.id = $1", op_id, plan["installation"],
                              plan["being"])
    if row is None or row["state"] == "superseded" or row["operation_id"] != op_id:
        raise Refused(f"operation {op_id} no longer holds {plan['being']}; it was superseded or replaced")


async def _admissions(conn, plan: dict) -> None:
    """Each outside-admission step needs the owner's trust decision on exactly the evidence it names."""
    from lifecycle import admission
    for step in plan["steps"]:
        if step["key"].startswith("outside-admission:") and not await admission.admitted(
                conn, installation=plan["installation"], being=plan["being"],
                evidence_sha256=step["evidence_sha256"]):
            raise Refused(f"{plan['being']}'s outside is not admitted by the owner on evidence "
                          f"{step['evidence_sha256']}; nothing is applied")


async def _apply(conn, plan_sha256: str, provider) -> dict:
    plan_row = await conn.fetchrow("SELECT p.*, c.operation FROM lifecycle.plans p "
                                   "JOIN lifecycle.confirmations c ON c.plan_sha256 = p.sha256 WHERE p.sha256 = $1",
                                   plan_sha256)
    if plan_row is None:
        raise Refused(f"plan {plan_sha256} is not confirmed by the owner; nothing is applied")
    plan = json.loads(plan_row["plan"])
    if plan_sha256 != plan_sha256_of(plan):
        raise Refused("stored plan does not match its id")
    if not await conn.fetchval("SELECT 1 FROM lifecycle.operations WHERE plan_sha256 = $1 AND state = 'done'",
                               plan_sha256):
        await _admissions(conn, plan)  # before any operation or effect: its trust criteria are already decided
    async with conn.transaction():
        op = await conn.fetchrow("SELECT * FROM lifecycle.operations WHERE plan_sha256 = $1 FOR UPDATE", plan_sha256)
        if op is None:
            if plan["role"] == "being":
                # Prime first: a being is provisioned only after the installation's Prime bootstrap is done.
                prime = await conn.fetchval(
                    "SELECT 1 FROM lifecycle.beings b JOIN lifecycle.operations o ON o.id = b.operation_id "
                    "WHERE b.installation = $1 AND b.role = 'prime' AND o.state = 'done'", plan["installation"])
                if prime is None:
                    raise Refused(f"installation {plan['installation']} has no completed Prime; provision Prime first")
            current = await conn.fetchrow(
                "SELECT b.role, o.id, o.state FROM lifecycle.beings b JOIN lifecycle.operations o "
                "ON o.id = b.operation_id WHERE b.installation = $1 AND b.being = $2 FOR UPDATE OF b",
                plan["installation"], plan["being"])
            if current is not None:
                if current["role"] != plan["role"]:
                    raise Refused(f"{plan['being']} is registered as {current['role']}, not {plan['role']}")
                if current["state"] == "applying":
                    raise Refused(f"{plan['being']} has unfinished operation {current['id']}; the owner supersedes "
                                  "it before a new plan proceeds")
            op = await conn.fetchrow("INSERT INTO lifecycle.operations (plan_sha256, state) VALUES ($1, 'applying') "
                                     "RETURNING *", plan_sha256)
            try:
                async with conn.transaction():
                    await conn.execute("INSERT INTO lifecycle.beings (installation, being, role, operation_id) "
                                       "VALUES ($1, $2, $3, $4) ON CONFLICT (installation, being) DO UPDATE "
                                       "SET operation_id = EXCLUDED.operation_id", plan["installation"],
                                       plan["being"], plan["role"], op["id"])
            except Exception as error:
                if "one_prime_per_installation" in str(error):
                    raise Refused(f"installation {plan['installation']} already has a Prime") from None
                raise
    if op["state"] == "done":
        return await _summary(conn, op["id"], plan_sha256)
    done = {r["key"] for r in await conn.fetch("SELECT key FROM lifecycle.steps WHERE operation_id = $1", op["id"])}
    for position, step in enumerate(plan["steps"], 1):
        if step["key"] in done:
            continue
        await _authorized(conn, op["id"], plan)
        if step["key"].startswith("outside-admission:"):
            await _admissions(conn, plan)
        # The provider's idempotency identity is this plan's step, not the resource: a changed plan for the same
        # resource is a different operation, and a retry of the same one repeats nothing.
        receipt = provider.apply(step, operation=f"{plan['installation']}:{plan_sha256}:{step['key']}")
        await conn.execute("INSERT INTO lifecycle.steps (operation_id, position, key, receipt) "
                           "VALUES ($1, $2, $3, $4::jsonb) ON CONFLICT (operation_id, key) DO NOTHING",
                           op["id"], position, step["key"], json.dumps(receipt))
    await _authorized(conn, op["id"], plan)
    await conn.execute("UPDATE lifecycle.operations SET state = 'done', finished_at = clock_timestamp() "
                       "WHERE id = $1 AND state = 'applying'", op["id"])
    return await _summary(conn, op["id"], plan_sha256)


def plan_sha256_of(plan: dict) -> str:
    return plan_sha256(plan)


async def _summary(conn, operation_id: int, sha: str) -> dict:
    op = await conn.fetchrow("SELECT * FROM lifecycle.operations WHERE id = $1", operation_id)
    steps = await conn.fetch("SELECT position, key FROM lifecycle.steps WHERE operation_id = $1 ORDER BY position",
                             operation_id)
    return {"plan": sha, "operation": operation_id, "state": op["state"], "steps": [r["key"] for r in steps]}


async def inspect(conn, *, installation: str, being: str = None) -> dict:
    """The owner's whole view of provisioning for one installation (or one being in it): registered beings, every
    operation with its step receipts and any supersession, and every plan with its content and confirmation."""
    def rows(records):
        return [{k: (v.isoformat() if hasattr(v, "isoformat") else json.loads(v) if k in ("plan", "receipt")
                     and isinstance(v, str) else v) for k, v in dict(r).items()} for r in records]
    beings = await conn.fetch("SELECT being, role, operation_id FROM lifecycle.beings WHERE installation = $1 "
                              "AND ($2::text IS NULL OR being = $2) ORDER BY being", installation, being)
    operations = rows(await conn.fetch(
        "SELECT o.*, p.being, p.kind, s.operation AS superseded_by, s.actor AS superseded_actor, "
        "s.reason AS superseded_reason FROM lifecycle.operations o JOIN lifecycle.plans p ON p.sha256 = o.plan_sha256 "
        "LEFT JOIN lifecycle.supersessions s ON s.operation_id = o.id "
        "WHERE p.installation = $1 AND ($2::text IS NULL OR p.being = $2) ORDER BY o.id", installation, being))
    for op in operations:
        op["steps"] = rows(await conn.fetch("SELECT position, key, receipt FROM lifecycle.steps "
                                            "WHERE operation_id = $1 ORDER BY position", op["id"]))
    plans = rows(await conn.fetch(
        "SELECT p.sha256, p.kind, p.being, p.role, p.proposed_by, p.proposed_at, p.plan, c.operation AS confirmed_by, "
        "c.actor AS confirmed_actor FROM lifecycle.plans p LEFT JOIN lifecycle.confirmations c "
        "ON c.plan_sha256 = p.sha256 WHERE p.installation = $1 AND ($2::text IS NULL OR p.being = $2) "
        "ORDER BY p.proposed_at, p.sha256", installation, being))
    return {"beings": rows(beings), "operations": operations, "plans": plans}


def being_plan(kind: str, installation: str, inside: dict, outside: dict, admission_evidence: str = None) -> dict:
    """The plan for a being, Prime or any other, from both of its side configurations: every agent is a pair. A
    being's plan names the conformance evidence its outside's admission relies on; Prime's has none."""
    being = inside["being"]
    if outside is None or outside["being"] != being or outside["dialogue"] != inside["dialogue"]:
        raise ValueError("a plan needs both side configurations, naming the same being and dialogue")
    steps = [{"key": f"matrix-account:{cfg['matrix_id']}", "do": "matrix_account", "matrix_id": cfg["matrix_id"]}
             for cfg in (inside, outside)]
    rooms = [inside["dialogue"]] + ([inside["self_room"]] if "self_room" in inside else [])
    for room in rooms:
        steps.append({"key": f"matrix-room:{room['room_id']}", "do": "matrix_room", "room_id": room["room_id"],
                      "members": sorted(room.get("allowed_members", [inside["matrix_id"]]))})
    steps.append({"key": f"being-store:{being}", "do": "being_store", "being": being})
    for side, cfg in (("inside", inside), ("outside", outside)):
        steps += [{"key": f"side-config:{being}/{side}", "do": "side_config", "being": being, "side": side,
                   "config_sha256": plan_sha256(cfg)},
                  {"key": f"self-file:{being}/{side}", "do": "self_file", "being": being, "side": side,
                   "path": cfg["self_file"]},
                  {"key": f"memory-grant:{being}/{side}", "do": "memory_grant", "being": being, "side": side,
                   "rooms": sorted({s["room_id"] for s in (cfg.get("passive_memory") or {}).get("scopes", [])}
                                   | {cfg["dialogue"]["room_id"]})}]
    steps.append({"key": f"owner-binding:{being}", "do": "owner_binding", "being": being,
                  "sides": ["inside", "outside"]})
    if KINDS[kind] == "being":
        steps.append({"key": f"outside-admission:{being}", "do": "admit_outside", "being": being,
                      "evidence_sha256": admission_evidence})
    elif admission_evidence is not None:
        raise ValueError("Prime's bootstrap has no outside admission evidence")
    plan = {"kind": kind, "installation": installation, "being": being, "role": KINDS[kind], "steps": steps}
    validate(plan)
    return plan
