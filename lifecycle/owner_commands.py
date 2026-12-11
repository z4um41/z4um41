"""Owner commands: a strict text form, accepted from the bound owner in the control room or from the host (#97).

No model reads or interprets a command. A Matrix command counts only when the authenticated homeserver reports it
as an m.room.message from the bound owner's account in the bound control room; text anywhere else, or from anyone
else, is never a command. The host surface (tools/owner) works without Prime; its authority is the host account.
Every effect records the surface it came through: the Matrix event id, or the host user.

  zaum inspect-stop <being> <side>
  zaum clear-stop <being> <side> <fingerprint> <why...>     fingerprint: first 16 hex of the record's SHA-256
  zaum inspect-allowance <id>
  zaum stop-allowance <id> <why...>
  zaum reopen-allowance <id> <stop receipt id> <why...>      the receipt id inspect-allowance shows for its stop
  zaum inspect-admissions <being> <side>                       outstanding and uncertain tool admissions
  zaum reconcile-admission <being> <side> <admission> <known|lost> <why...>
  zaum inspect-work <being> <side>                             work stopped on its allowance or context fit
  zaum inspect-grants <being>                                  inside tool proposals, grants and active grants
  zaum propose-tool <being> <tool> <definition sha256> <seconds|none> <purpose...>   the owner's own proposal
  zaum grant-tool <being> <proposal id> <why...>               grants that exact proposal
  zaum revoke-grant <being> <grant id> <why...>
  zaum reopen-work <being> <side> <work id> <stop sha256> <why...>   the fingerprint inspect-work shows
  zaum inspect-provisioning <being|all>                        beings, operations with receipts, plans
  zaum confirm-plan <plan sha256> <why...>                     confirms that exact proposed plan
  zaum supersede-operation <operation id> <why...>             retires an unfinished operation
  zaum apply-plan <plan sha256>                                applies or resumes a confirmed plan
  zaum inspect-admission <being>                               conformance evidence for its outside, and decisions
  zaum record-admission <being> <start ms> <end ms>           observes one probe and stores its conformance record
  zaum admit-outside <being> <evidence sha256> <why...>        the trust decision on exactly that evidence
  zaum inspect-memory <room id> [earlier]                      stored chunks with provenance, newest first, paged
  zaum inspect-memory-operations <being> [earlier]             a being's embedding receipts and searches, paged
  zaum inspect-memory-operation <being> <operation>           saved memory result, source chunks and model admission
  zaum inspect-schedules <being>                               the being's scheduled messages
  zaum cancel-schedule <being> <schedule id> <why...>          cancels one, with a receipt
  zaum inspect-envelope                                        the installation envelope and what is left
  zaum stop-envelope <why...>                                  stops it: every later funded call is refused

Allowance controls are written with a durable receipt keyed by the command's operation (its Matrix event id, or a
fresh id per host invocation): a replayed event returns the saved receipt and changes nothing, and a reopen lifts
only the stop it names.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

from lifecycle import dialogue_stop

LIFECYCLE_VERBS = {"inspect-provisioning", "confirm-plan", "supersede-operation", "apply-plan",
                   "inspect-admission", "admit-outside", "record-admission"}
MEMORY_DB_VERBS = {"inspect-memory-operation", "inspect-memory-operations", "inspect-memory"}
MODEL_DB_VERBS = {"inspect-allowance", "stop-allowance", "reopen-allowance", "inspect-admissions",
                  "reconcile-admission", "inspect-envelope", "stop-envelope"} | LIFECYCLE_VERBS | MEMORY_DB_VERBS
VERBS = {"inspect-admissions": 2, "reconcile-admission": 5, "inspect-stop": 2, "clear-stop": 4, "inspect-allowance": 1, "stop-allowance": 2, "reopen-allowance": 3,
         "inspect-work": 2, "reopen-work": 5, "inspect-grants": 1, "propose-tool": 5, "grant-tool": 3,
         "revoke-grant": 3, "inspect-provisioning": 1, "confirm-plan": 2, "supersede-operation": 2,
         "apply-plan": 1, "inspect-admission": 1, "admit-outside": 3, "record-admission": 3, "inspect-envelope": 0, "stop-envelope": 1,
         "inspect-memory-operation": 2, "inspect-memory-operations": 1, "inspect-memory": 1,
         "inspect-schedules": 1, "cancel-schedule": 3}
NAME = re.compile(r"[a-z][a-z0-9_-]{0,63}")


class NotACommand(ValueError):
    """The text is not an owner command; nothing is done."""


@dataclass(frozen=True)
class Command:
    verb: str
    args: tuple
    via: str        # the surface and who: "matrix:<event id>" or "host:<user>(uid=<n>)"
    operation: str  # unique per command: the Matrix event, or one host invocation


async def connect_being_store(binding, being: str):
    """A connection to `being`'s store from the owner binding, refused unless the database says it is logged in
    as <being>_owner: the role that alone may recover work and grant tools."""
    import asyncpg
    conn = await asyncpg.connect(binding.being_store(being))
    try:
        who = await conn.fetchval("SELECT current_user")
        if who != f"{being}_owner":
            raise PermissionError(f"{being}'s store connection is {who}, not {being}_owner")
    except BaseException:
        await conn.close()
        raise
    return conn


def fingerprint(record: dict) -> str:
    return hashlib.sha256(json.dumps(record, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def parse(text: str, via: str, operation: str = None) -> Command:
    if not isinstance(text, str):
        raise NotACommand("a command is text")
    words = text.strip().split()
    if len(words) < 2 or words[0] != "zaum" or words[1] not in VERBS:
        raise NotACommand(f"commands start with 'zaum' and one of {sorted(VERBS)}")
    verb, rest, need = words[1], words[2:], VERBS[words[1]]
    if verb in ("inspect-memory", "inspect-memory-operations") and len(rest) == need + 1:
        need += 1  # an optional continuation cursor from the previous page
    # The last argument of a verb that takes a reason keeps the rest of the line.
    args = rest[:need - 1] + [" ".join(rest[need - 1:])] if verb in ("reconcile-admission", "clear-stop", "stop-allowance",
                                                                     "reopen-allowance", "reopen-work",
                                                                     "propose-tool", "grant-tool",
                                                                     "revoke-grant", "confirm-plan",
                                                                     "supersede-operation",
                                                                     "stop-envelope",
                                                                     "cancel-schedule",
                                                                     "admit-outside") else rest
    if len(args) != need or any(not a for a in args):
        raise NotACommand(f"{verb} takes {need} argument(s)")
    if verb in ("inspect-envelope", "stop-envelope"):
        pass  # no arguments beyond stop-envelope's reason
    elif verb in ("inspect-schedules", "cancel-schedule"):
        if not NAME.fullmatch(args[0]):
            raise NotACommand("name a being")
        if verb == "cancel-schedule":
            if not re.fullmatch(r"[1-9][0-9]{0,17}", args[1]):
                raise NotACommand("cancel-schedule names the schedule id that inspect-schedules shows")
            args = [args[0], int(args[1]), args[2]]
    elif verb in LIFECYCLE_VERBS:
        if verb == "record-admission":
            if not NAME.fullmatch(args[0]) or not all(re.fullmatch(r"[0-9]{1,16}", a) for a in args[1:]):
                raise NotACommand("record-admission names a being and the window's start and end in ms")
            args = [args[0], int(args[1]), int(args[2])]
        if verb in ("inspect-admission", "admit-outside") and not NAME.fullmatch(args[0]):
            raise NotACommand("name a being")
        if verb == "admit-outside" and not re.fullmatch(r"[0-9a-f]{64}", args[1]):
            raise NotACommand("admit-outside names the evidence's 64-hex sha256 that inspect-admission shows")
        if verb == "inspect-provisioning" and not NAME.fullmatch(args[0]):
            raise NotACommand("inspect-provisioning names a being, or all")
        if verb in ("confirm-plan", "apply-plan") and not re.fullmatch(r"[0-9a-f]{64}", args[0]):
            raise NotACommand(f"{verb} names the plan's 64-hex sha256 that inspect-provisioning shows")
        if verb == "supersede-operation":
            if not re.fullmatch(r"[1-9][0-9]{0,17}", args[0]):
                raise NotACommand("supersede-operation names the operation id that inspect-provisioning shows")
            args = [int(args[0]), args[1]]
    elif verb == "inspect-memory":
        if not re.fullmatch(r"![A-Za-z0-9._=/+-]{1,255}:[A-Za-z0-9.:-]{1,255}", args[0]):
            raise NotACommand("inspect-memory names a Matrix room id")
        if len(args) == 2:
            if not re.fullmatch(r"[1-9][0-9]{0,17}", args[1]):
                raise NotACommand("inspect-memory's cursor is the earlier value it showed")
            args = [args[0], int(args[1])]
    elif verb == "inspect-memory-operations":
        if not NAME.fullmatch(args[0]):
            raise NotACommand("name an owned being or memory-indexer")
        if len(args) == 2:
            from lifecycle import owner_memory
            try:
                owner_memory.parse_cursor(args[1])
            except ValueError as error:
                raise NotACommand(str(error)) from None
    elif verb in MEMORY_DB_VERBS:
        if not NAME.fullmatch(args[0]):
            raise NotACommand("name an owned being or memory-indexer")
        if not re.fullmatch(r"[A-Za-z0-9._:-]{1,200}", args[1]):
            raise NotACommand("name the memory embedding operation")
    elif verb in ("inspect-grants", "propose-tool", "grant-tool", "revoke-grant"):
        if not NAME.fullmatch(args[0]):
            raise NotACommand("name a being")
        if verb == "propose-tool":
            if (not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", args[1]) or not re.fullmatch(r"[0-9a-f]{64}", args[2])
                    or not (args[3] == "none" or re.fullmatch(r"[1-9][0-9]{0,8}", args[3]))):
                raise NotACommand("propose-tool names a tool, its 64-hex definition digest and seconds or none")
            args = [args[0], args[1], args[2], None if args[3] == "none" else int(args[3]), args[4]]
        elif verb == "grant-tool" and not re.fullmatch(r"[0-9a-f]{64}", args[1]):
            raise NotACommand("grant-tool names the proposal's 64-hex id")
        elif verb == "revoke-grant":
            if not re.fullmatch(r"[1-9][0-9]{0,17}", args[1]):
                raise NotACommand("revoke-grant names the grant id")
            args = [args[0], int(args[1]), args[2]]
    elif verb in ("inspect-work", "reopen-work"):
        if not NAME.fullmatch(args[0]) or args[1] not in ("inside", "outside"):
            raise NotACommand("name a being and inside or outside")
        if verb == "reopen-work":
            if not re.fullmatch(r"[1-9][0-9]{0,17}", args[2]) or not re.fullmatch(r"[0-9a-f]{64}", args[3]):
                raise NotACommand("reopen-work names the work id and the stop's 64-hex sha256 from inspect-work")
            args = [args[0], args[1], int(args[2]), args[3], args[4]]
    elif verb in ("inspect-admissions", "reconcile-admission"):
        if not NAME.fullmatch(args[0]) or args[1] not in ("inside", "outside"):
            raise NotACommand("name a being and inside or outside")
        if verb == "reconcile-admission":
            if not re.fullmatch(r"[1-9][0-9]{0,17}", args[2]) or args[3] not in ("known", "lost"):
                raise NotACommand("reconcile-admission names the admission id and known or lost")
            args = [args[0], args[1], int(args[2]), args[3], args[4]]
    elif verb in ("inspect-stop", "clear-stop"):
        if not NAME.fullmatch(args[0]) or args[1] not in ("inside", "outside"):
            raise NotACommand("name a being and inside or outside")
        if verb == "clear-stop" and not re.fullmatch(r"[0-9a-f]{16}", args[2]):
            raise NotACommand("clear-stop names the record by the 16-hex fingerprint inspect-stop shows")
    else:
        if not re.fullmatch(r"[1-9][0-9]{0,17}", args[0]):
            raise NotACommand("name an allowance by its id")
        if verb == "reopen-allowance" and not re.fullmatch(r"[1-9][0-9]{0,17}", args[1]):
            raise NotACommand("reopen-allowance names the stop receipt id that inspect-allowance shows")
        args = [int(args[0]), *([int(args[1])] if verb == "reopen-allowance" else []), *args[1 + (verb == "reopen-allowance"):]]
    if not isinstance(operation, str) or not operation:
        raise NotACommand("a command carries its operation id")
    return Command(verb, tuple(args), via, operation)


def from_matrix(room_id: str, event: dict, binding) -> Command:
    """The owner's command in a homeserver-reported event, or NotACommand. The caller passes events from its
    authenticated sync only; this checks the room, the sender and the event type, never names in the text."""
    if room_id != binding.control_room_id:
        raise NotACommand("owner commands are read from the bound control room only")
    if event.get("type") != "m.room.message" or event.get("sender") != binding.owner_matrix_id:
        raise NotACommand("only the bound owner's messages are commands")
    content = event.get("content") or {}
    if (content.get("m.relates_to") or {}).get("rel_type") == "m.replace":
        raise NotACommand("an edit is not a new command")
    event_id = event.get("event_id")
    if not isinstance(event_id, str) or not event_id.startswith("$"):
        raise NotACommand("a command needs its Matrix event id")
    return parse(content.get("body"), f"matrix:{event_id}", f"matrix:{event_id}")


def host_identity() -> str:
    """The executing OS identity from the effective uid, never from LOGNAME or USER. Under sudo this is the
    target account (usually root), with the invoking real uid beside it."""
    import os
    import pwd
    euid, uid = os.geteuid(), os.getuid()
    name = pwd.getpwuid(euid).pw_name
    return f"{name}(uid={euid})" + (f" real uid {uid}" if uid != euid else "")


def from_host(argv: list, identity: str, invocation: str) -> Command:
    if not isinstance(identity, str) or not identity or not isinstance(invocation, str) or not invocation:
        raise NotACommand("the host surface records its OS identity and a fresh invocation id")
    via = f"host:{identity}"
    return parse(" ".join(["zaum", *argv]), via, f"{via}:{invocation}")


async def execute(command: Command, *, binding, installation: dict, conn=None, being_conn=None,
                  provider=None, observer=None, memory_conn=None) -> dict:
    """Carries out one command; allowance and lifecycle verbs need a model database connection as zaum_models,
    work verbs an async `being_conn(being)` giving a connection to that being's store as <being>_owner, and
    apply-plan the surface's provisioning provider (none is configured on either surface yet)."""
    verb, args, owner = command.verb, command.args, binding.owner_matrix_id
    if verb in ("inspect-schedules", "cancel-schedule"):
        from lifecycle import owner_schedules
        binding.self_file(args[0], "inside")  # an owned inside of this installation, or PermissionError
        if being_conn is None:
            raise ValueError(f"{verb} needs the being's store")
        store = await being_conn(args[0])
        try:
            if verb == "inspect-schedules":
                return {"schedules": await owner_schedules.inspect(store)}
            actor = owner if command.via.startswith("matrix:") else command.via
            return await owner_schedules.cancel(store, schedule_id=args[1], operation=command.operation, actor=actor,
                                                surface=command.via, reason=args[2])
        finally:
            await store.close()
    if verb in ("inspect-envelope", "stop-envelope"):
        from apis.model import envelope
        if conn is None:
            raise ValueError(f"{verb} needs the model database")
        if verb == "inspect-envelope":
            return await envelope.inspect(conn)
        actor = owner if command.via.startswith("matrix:") else command.via
        got = await envelope.stop(conn, operation=command.operation, actor=actor, surface=command.via,
                                  reason=args[0])
        return {k: (v.isoformat() if hasattr(v, "isoformat") else str(v) if hasattr(v, "as_tuple") else v)
                for k, v in got.items()}
    if verb in MEMORY_DB_VERBS:
        if conn is None or memory_conn is None:
            raise ValueError(f"{verb} needs model-ledger and read-only memory connections")
        binding.memory_store_dsn()  # no memory access unless the installation owner bound the read-only DSN
        from lifecycle import owner_memory
        if verb == "inspect-memory":
            return await owner_memory.inspect_room(memory_conn, args[0], args[1] if len(args) == 2 else None)
        being = args[0]
        if being != "memory-indexer" and not any(key.startswith(f"{being}/") for key in binding.self_files):
            raise PermissionError(f"{being} is not an owned memory principal in this installation")
        if verb == "inspect-memory-operations":
            return await owner_memory.list_operations(memory_conn, being, args[1] if len(args) == 2 else None)
        return await owner_memory.inspect_operation(conn, memory_conn, being=being, operation=args[1])
    if verb in LIFECYCLE_VERBS:
        from lifecycle import provisioning
        if conn is None:
            raise ValueError(f"{verb} needs the model database")
        actor = owner if command.via.startswith("matrix:") else command.via
        if verb in ("inspect-admission", "admit-outside", "record-admission"):
            from lifecycle import admission
            if verb == "record-admission":
                if observer is None:
                    raise provisioning.Refused("no Matrix observer is configured on this surface; nothing is recorded")
                events, expect = await admission.observe(observer, args[0], [args[1], args[2]])
                got = await admission.record_evidence(conn, installation=binding.installation, being=args[0],
                                                      events=events, expect=expect, recorded_by=actor)
                return {"sha256": got["sha256"], "pass": got["pass"], "checks": got["record"]["checks"]}
            if verb == "inspect-admission":
                return {"evidence": await admission.inspect(conn, installation=binding.installation, being=args[0])}
            got = await admission.admit(conn, installation=binding.installation, being=args[0],
                                        evidence_sha256=args[1], operation=command.operation, actor=actor,
                                        surface=command.via, reason=args[2])
            return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in got.items()}
        if verb == "inspect-provisioning":
            return await provisioning.inspect(conn, installation=binding.installation,
                                              being=None if args[0] == "all" else args[0])
        if verb == "confirm-plan":
            return await provisioning.confirm(conn, plan_sha256=args[0], installation=binding.installation,
                                              operation=command.operation, actor=actor, surface=command.via,
                                              reason=args[1])
        if verb == "supersede-operation":
            return await provisioning.supersede(conn, operation_id=args[0], installation=binding.installation,
                                                operation=command.operation, actor=actor, surface=command.via,
                                                reason=args[1])
        if provider is None:
            raise provisioning.Refused("no provisioning provider is configured on this surface; nothing is applied")
        plan = await conn.fetchval("SELECT installation FROM lifecycle.plans WHERE sha256 = $1", args[0])
        if plan != binding.installation:
            raise provisioning.Refused(f"there is no plan {args[0]} in installation {binding.installation}")
        return await provisioning.apply(conn, args[0], provider)
    if verb in ("inspect-grants", "propose-tool", "grant-tool", "revoke-grant"):
        from lifecycle import tool_grants
        binding.self_file(args[0], "inside")  # an owned inside of this installation, or PermissionError
        if being_conn is None:
            raise ValueError(f"{verb} needs the being's store")
        store = await being_conn(args[0])
        actor = owner if command.via.startswith("matrix:") else command.via
        try:
            if verb == "inspect-grants":
                return await tool_grants.inspect(store, installation=binding.installation, being=args[0])
            if verb == "propose-tool":
                return {"proposal": await tool_grants.propose(
                    store, installation=binding.installation, tool=args[1], definition_sha256=args[2],
                    purpose=args[4], expires_in_s=args[3], proposed_by=actor)}
            if verb == "grant-tool":
                return await tool_grants.grant(store, installation=binding.installation, proposal=args[1],
                                               operation=command.operation, actor=actor, surface=command.via,
                                               reason=args[2])
            return await tool_grants.revoke(store, grant_id=args[1], operation=command.operation, actor=actor,
                                            surface=command.via, reason=args[2])
        finally:
            await store.close()
    if verb in ("inspect-work", "reopen-work"):
        from lifecycle import work_recovery
        binding.self_file(args[0], args[1])  # an owned side of this installation, or PermissionError
        if being_conn is None:
            raise ValueError(f"{verb} needs the being's store")
        store = await being_conn(args[0])
        try:
            if verb == "inspect-work":
                return {"stopped": await work_recovery.inspect(store, args[1])}
            actor = owner if command.via.startswith("matrix:") else command.via
            return await work_recovery.reopen(store, work=args[2], side=args[1], stop_sha256=args[3],
                                              operation=command.operation, actor=actor, surface=command.via,
                                              reason=args[4])
        finally:
            await store.close()
    if verb == "inspect-stop":
        record = dialogue_stop.inspect(binding.self_file(*args))
        return {"stopped": record is not None, "record": record,
                "fingerprint": fingerprint(record) if record else None}
    if verb == "clear-stop":
        self_file = binding.self_file(args[0], args[1])
        record = dialogue_stop.inspect(self_file)
        if record is None or fingerprint(record) != args[2]:
            raise dialogue_stop.Refused("that is not the current stop record; inspect it again")
        return dialogue_stop.clear(self_file, sender=owner, installation=installation, expect=record, why=args[3],
                                   via=command.via)
    from apis.model import allowances as al
    if verb in ("inspect-admissions", "reconcile-admission"):
        from apis.model import tools as tool_ledger
        binding.self_file(args[0], args[1])  # an owned side of this installation, or PermissionError
        if conn is None:
            raise ValueError(f"{verb} needs the model database")
        if verb == "inspect-admissions":
            return {"admissions": await tool_ledger.inspect(conn, being=args[0], side=args[1])}
        actor = owner if command.via.startswith("matrix:") else command.via
        got = await tool_ledger.reconcile(conn, being=args[0], side=args[1], admission_id=args[2], resolution=args[3],
                                          operation=command.operation, actor=actor, surface=command.via,
                                          reason=args[4])
        return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in got.items()}
    if conn is None:
        raise ValueError(f"{verb} needs the model database")
    if verb == "inspect-allowance":
        if await conn.fetchval("SELECT 1 FROM models.allowances WHERE id = $1", args[0]) is None:
            raise al.Refused(f"there is no allowance {args[0]}")
        return await al.governing(conn, args[0])
    actor = owner if command.via.startswith("matrix:") else command.via
    if verb == "stop-allowance":
        receipt = await al.control_stop(conn, args[0], operation=command.operation, actor=actor,
                                        surface=command.via, why=args[1])
    else:
        receipt = await al.control_reopen(conn, args[0], args[1], operation=command.operation, actor=actor,
                                          surface=command.via, why=args[2])
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in receipt.items()}
