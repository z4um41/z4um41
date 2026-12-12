"""The owner's verbs over the outside registry (internal-dialogue 3.1). Prints SQL for psql as postgres:

    python tools/outside_registry.py register prime prime-outside primary-host zaum-prime-outside.service \
        zaum-prime --reason "Prime's outside" | sudo -u postgres psql -X -d zaum_models
    python tools/outside_registry.py grant 3 being --operations dialogue.send,dialogue.read --reason "its dialogue"
    python tools/outside_registry.py revoke-grant 7 --reason "..."
    python tools/outside_registry.py deregister 3 --reason "..."

Each runs as zaum_models in one transaction and prints the resulting row. Nothing is ever deleted: deregistering
and revoking only mark the row, once.
"""
import argparse
import json
import re
import sys

SET_BY = "owner: tools/outside_registry.py"
SERVICES = ("being", "model", "memory")


def q(s) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def wrap(sql: str) -> str:
    return f"\\set ON_ERROR_STOP 1\nBEGIN;\nSET ROLE zaum_models;\n{sql}\nCOMMIT;\n"


def main(argv) -> str:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="verb", required=True)
    r = sub.add_parser("register")
    for name in ("being", "name", "host", "unit", "unix_user"):
        r.add_argument(name)
    g = sub.add_parser("grant")
    g.add_argument("outside_id", type=int)
    g.add_argument("service", choices=SERVICES)
    g.add_argument("--operations", required=True)
    g.add_argument("--data", default="{}")
    g.add_argument("--expires-at")
    rv = sub.add_parser("revoke-grant")
    rv.add_argument("grant_id", type=int)
    d = sub.add_parser("deregister")
    d.add_argument("outside_id", type=int)
    for parser in (r, g, rv, d):
        parser.add_argument("--reason", required=True)
    a = p.parse_args(argv)
    if a.verb == "register":
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,62}", a.being):
            p.error("a being is named by lowercase letters, digits and hyphens")
        if not a.unit.endswith(".service"):
            p.error("an outside is a systemd service unit")
        return wrap(f"INSERT INTO models.outsides (being, name, host, unit, unix_user, registered_by, reason) VALUES "
                    f"({q(a.being)}, {q(a.name)}, {q(a.host)}, {q(a.unit)}, {q(a.unix_user)}, {q(SET_BY)}, "
                    f"{q(a.reason)}) RETURNING *;")
    if a.verb == "grant":
        ops = [o for o in a.operations.split(",") if o]
        if not ops or any(not re.fullmatch(r"[a-z_]+(\.[a-z_]+)*", o) for o in ops):
            p.error("--operations is a comma-separated list such as dialogue.send,dialogue.read")
        try:
            data = json.loads(a.data)
        except json.JSONDecodeError as e:
            p.error(f"--data is not JSON: {e}")
        if not isinstance(data, dict):
            p.error("--data is a JSON object")
        expires = "NULL" if a.expires_at is None else f"{q(a.expires_at)}::timestamptz"
        arr = "ARRAY[" + ",".join(q(o) for o in ops) + "]::text[]"
        return wrap(f"INSERT INTO models.outside_grants (outside_id, service, operations, data, granted_by, reason, "
                    f"expires_at) VALUES ({a.outside_id}, {q(a.service)}, {arr}, {q(json.dumps(data))}::jsonb, "
                    f"{q(SET_BY)}, {q(a.reason)}, {expires}) RETURNING *;")
    if a.verb == "revoke-grant":
        return wrap(f"UPDATE models.outside_grants SET revoked_by = {q(SET_BY)}, revoked_at = clock_timestamp(), "
                    f"revoked_reason = {q(a.reason)} WHERE id = {a.grant_id} RETURNING *;\n"
                    f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM models.outside_grants WHERE id = {a.grant_id}) THEN "
                    f"RAISE EXCEPTION 'there is no outside grant {a.grant_id}'; END IF; END $$;")
    return wrap(f"UPDATE models.outsides SET deregistered_by = {q(SET_BY)}, deregistered_at = clock_timestamp(), "
                f"deregistered_reason = {q(a.reason)} WHERE id = {a.outside_id} RETURNING *;\n"
                f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM models.outsides WHERE id = {a.outside_id}) THEN "
                f"RAISE EXCEPTION 'there is no outside {a.outside_id}'; END IF; END $$;")


if __name__ == "__main__":
    sys.stdout.write(main(sys.argv[1:]))
