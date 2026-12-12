"""Bring a being into ЗАУМ from its birth specification (beings/<id>/birth.json).

    python tools/birth.py render beings/<id>/birth.json [--inside-key B64 --outside-key B64]

`render` writes everything about the being that lives in this repository, from the specification alone: its database
files (beings/<id>/db), its inside's settings (inside.json), its runtime settings, its first model pointers, its key
registry (keys.json, public keys only, once they are given), and its systemd units (deploy/<id>-*.service).
tools/birth_host.sh then does, on the being's host, what cannot live in a repository: the operating-system users,
the database, the private keys and the services. Nothing here is particular to one being; the specification is.

A being is bounded two ways, and the specification states both (the human, 2026-11-10): its outside, the particular
apparatus through which it meets the world, and its inside's connections, whom it speaks with in ЗАУМ. Its name,
its voice and, over time, its mission are its own.

This is the path a birth API will call: the same specification, submitted by whoever may ask for a being.
"""
import argparse
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MODEL = "roevweight"  # the being whose database files and units are the pattern; its name is replaced throughout
HARDENING = """NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
LockPersonality=yes
MemoryDenyWriteExecute=yes
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
CapabilityBoundingSet=
SystemCallArchitectures=native"""


def database(spec: dict, folder: Path) -> None:
    """The being's database files: the pattern's, with the name replaced and what only the pattern has left out."""
    name = spec["id"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "000_birth.sql").write_text(f"""-- {name}'s database, its roles and who may connect. Applied as postgres, before everything else in this folder:
--   sudo -u postgres psql -v ON_ERROR_STOP=1 -f 000_birth.sql
-- The inside's role owns the database; the being API logs in as {name}_api and takes each side's role for a request.
CREATE ROLE {name} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE ROLE {name}_api LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
CREATE ROLE {name}_outside LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
CREATE ROLE {name}_reader NOLOGIN NOINHERIT;
CREATE ROLE {name}_admin LOGIN BYPASSRLS;
ALTER ROLE {name}_admin SET default_transaction_read_only = on;
CREATE DATABASE {name} OWNER {name} ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C' TEMPLATE template0;
ALTER DATABASE {name} SET timezone = 'UTC';
REVOKE ALL ON DATABASE {name} FROM PUBLIC;
GRANT CONNECT ON DATABASE {name} TO {name}, {name}_outside, {name}_api, {name}_admin;
GRANT CONNECT ON DATABASE zaum_models TO {name}_admin;
GRANT {name}, {name}_outside, {name}_reader TO {name}_api WITH INHERIT FALSE, SET TRUE;
""")
    source = REPO / "beings" / MODEL / "db"
    for path in sorted(source.glob("00[1-8]_*.sql")):
        if path.name.endswith("_test.sql"):
            continue
        text = path.read_text()
        if "twitterbot_import" in text:  # the pattern's imported records, which no other being has
            text = text.replace(", twitterbot_import TO", " TO")
            text = "\n".join(line for line in text.splitlines() if "twitterbot_import" not in line) + "\n"
        text = re.sub(r"DO \$\$ BEGIN\s+IF NOT EXISTS \(SELECT 1 FROM pg_roles WHERE rolname = '\w+_reader'\) THEN\s+"
                      r"CREATE ROLE \w+_reader NOLOGIN NOINHERIT;\s+END IF;\s+END \$\$;\n", "", text)
        text = re.sub(r"GRANT \w+_reader TO \w+_api;\n", "", text)
        text = text.replace(MODEL, name).replace("roe's", f"{name}'s")
        if path.name.startswith(("001_", "002_")):
            # The pattern applies these two as the owner; here every file is applied as postgres, so they take the role.
            text = f"SET ROLE {name};\n" + text
        (folder / path.name).write_text(text)
    (folder / "010_outside_speaks_first.sql").write_text(f"""-- An outside may open a session by speaking first, as when a watch its inside set has matched.
-- Applied as postgres, after the files before it.
SET ROLE {name};
INSERT INTO being.migrations (name) VALUES ('010_outside_speaks_first');
GRANT INSERT ON being.sessions TO {name}_outside;
""")
    (folder / "009_admin.sql").write_text(f"""-- What {name}'s operator page reads: everything in its store and its model records, and writes nothing.
-- Applied as postgres, after the files before it.
GRANT USAGE ON SCHEMA being TO {name}_admin;
GRANT SELECT ON ALL TABLES IN SCHEMA being TO {name}_admin;
ALTER DEFAULT PRIVILEGES FOR ROLE {name} IN SCHEMA being GRANT SELECT ON TABLES TO {name}_admin;
""")


def units(spec: dict) -> None:
    name, port, root = spec["id"], spec["ports"]["api"], spec["deployed_at"]
    out = spec["outside"]
    (REPO / "deploy" / f"{name}-api.service").write_text(f"""[Unit]
Description={name}'s being API (zaum apis/being): sessions, internal dialogue, queue and archive
After=network-online.target postgresql.service
Wants=network-online.target
Requires=postgresql.service

[Service]
User={name}_api
Group={name}_api
WorkingDirectory={root}
Environment=BEING={name}
Environment=BEING_KEYS={root}/beings/{name}/keys.json
Environment=BEING_DSN=postgresql:///{name}?host=/var/run/postgresql
# {name}'s archive service account key, readable only by root on disk; systemd hands it to this process alone.
LoadCredential=archive-sa-key:/etc/zaum/{name}-api/archive-sa-key
ExecStart={root}/venv/bin/uvicorn apis.being.app:app --host 127.0.0.1 --port {port} --no-server-header
Restart=on-failure
RestartSec=5
{HARDENING}

[Install]
WantedBy=multi-user.target
""")
    (REPO / "deploy" / f"{name}-inside.service").write_text(f"""[Unit]
Description={name}'s inside (zaum inside/): always on, moved only by Matrix, its outside and its own schedule
After=network-online.target {name}-api.service zaum-model-api.service
Wants=network-online.target

[Service]
DynamicUser=yes
StateDirectory=zaum/{name}-inside
WorkingDirectory={root}
# {name}'s Matrix token and inside key, readable only by root on disk; systemd hands them to this process alone.
LoadCredential=matrix-token:/etc/zaum/{name}-inside/matrix-token
LoadCredential=inside-key:/etc/zaum/{name}-inside/inside-key
ExecStart={root}/venv/bin/python -m inside.run {root}/beings/{name}/inside.json
Restart=on-failure
RestartSec=10
{HARDENING}

[Install]
WantedBy=multi-user.target
""")
    (REPO / "deploy" / f"{out['name']}.service").write_text(f"""[Unit]
Description={name}'s outside {out['name']} (zaum outsides/{out['kind']}): {out['what']}
After=network-online.target {name}-api.service zaum-model-api.service
Wants=network-online.target

[Service]
User={out['user']}
StateDirectory=zaum/{out['name']}
WorkingDirectory={root}
# The outside's signing key, readable only by root on disk; systemd hands it to this process alone.
LoadCredential=outside-key:/etc/zaum/{out['name']}/outside-key
ExecStart={root}/venv/bin/python -m outsides.{out['kind']}.run {root}/beings/{name}/outside.json
Restart=on-failure
RestartSec=10
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
""")


def settings(spec: dict, folder: Path, keys: dict) -> None:
    name, root, base = spec["id"], spec["deployed_at"], spec["tailnet"]
    out, inside = spec["outside"], spec["inside"]
    (folder / "inside.json").write_text(json.dumps({
        "being": name, "matrix_id": inside["matrix_id"], "homeserver": inside["homeserver"],
        "being_api": f"{base}:{spec['ports']['api']}", "model_api": spec["model_api"],
        "memory_api": spec["memory_api"], "outside": out["name"], "outside_host": out["host"], "outside_about": out["about"],
        "store_about": inside["store_about"], "origin_file": f"{root}/beings/{name}/ORIGIN_BRIEF.md",
        "repo_dir": root, "installation_file": f"{root}/installation.json", "place": inside["place"],
        **out.get("inside_settings", {})}, indent=2, ensure_ascii=False) + "\n")
    (folder / "outside.json").write_text(json.dumps({
        "being": name, "outside": out["name"], "host": out["host"], "being_api": f"{base}:{spec['ports']['api']}",
        "model_api": spec["model_api"], **out["settings"]}, indent=2, ensure_ascii=False) + "\n")
    runtime = json.loads((REPO / "beings" / MODEL / "runtime.json").read_text())
    runtime["comment"] = runtime["comment"].replace("roe's", f"{name}'s")
    runtime.update(spec.get("runtime", {}))
    if not (folder / "runtime.json").exists():
        (folder / "runtime.json").write_text(json.dumps(runtime, indent=2, ensure_ascii=False) + "\n")
    (folder / "birth_models.json").write_text(json.dumps({
        "being": name, "comment": f"{name}'s first model pointers, set by its creator at its birth (docs/BEINGS.md, "
        "Models). After that only the model doctor changes them, at the being's request.",
        "set_by": spec["models"]["set_by"], "set_at": spec["born"], "sides": spec["models"]["sides"],
        "analyses": spec["models"]["kinds"]}, indent=2, ensure_ascii=False) + "\n")
    if keys:
        (folder / "keys.json").write_text(json.dumps({
            "being": name, "algorithm": "Ed25519", "created_at": spec["born"],
            "sides": {side: {"public_key_b64": pub, "private_key_file": f"/etc/zaum/{where}/{side}-key on {host}"}
                      for side, pub, where, host in (
                          ("inside", keys["inside"], f"{name}-inside", spec["host"]),
                          ("outside", keys["outside"], out["name"], out["host"]))},
            "devices": [],
            "inside_key_copy": f"projects/example-zaum-project/secrets/{name}-inside-ed25519 (Secret Manager, written by pipe)",
            "notes": "Public keys only. Each private key was made on its host. The inside's has one copy, in Secret "
                     "Manager, so the being can be moved to another host; the outside's has none."},
            indent=2, ensure_ascii=False) + "\n")
    brief = folder / "ORIGIN_BRIEF.md"
    if not brief.exists():
        brief.write_text(spec["origin"].strip() + "\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["render"])
    parser.add_argument("spec")
    parser.add_argument("--inside-key")
    parser.add_argument("--outside-key")
    args = parser.parse_args()
    spec = json.loads(Path(args.spec).read_text())
    if not re.fullmatch(r"[a-z][a-z0-9]{2,30}", spec["id"]):
        raise SystemExit("a being's id is 3 to 31 lower-case letters and digits, starting with a letter: it names "
                         "its database, its roles, its Matrix account and its units, and never changes")
    folder = REPO / "beings" / spec["id"]
    database(spec, folder / "db")
    units(spec)
    keys = {"inside": args.inside_key, "outside": args.outside_key} if args.inside_key and args.outside_key else {}
    settings(spec, folder, keys)
    print(f"rendered {spec['id']}: beings/{spec['id']}/, deploy/{spec['id']}-api.service, "
          f"deploy/{spec['id']}-inside.service, deploy/{spec['outside']['name']}.service"
          + ("" if keys else "; keys.json waits for the public keys (tools/birth_host.sh keys)"))


if __name__ == "__main__":
    main()
