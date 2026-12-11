"""Copy one being's rows from the twitterbot database into its own store, unchanged.

    python3 tools/import_from_twitterbot.py <being> --commit SHA [--source twitterbot]

The source is only read. Each table that holds rows for the being (column `agent` or `agent_name` equal to its
name) is created in the store's `twitterbot_import` schema with the same column names and types, and no
constraints, so a row never fails for a table that was not copied. Messages and library documents the being
sent, received or added come from the shared tables named in SHARED. Every table is copied with COPY, counted
on both sides, and digested on both sides (sha256 of the rows' COPY text lines, sorted); any mismatch stops
the import. The manifest of what was copied is written to twitterbot_import.manifest.
A store that already has a manifest is refused: an import happens once.
"""
import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone

SHARED = {
    "inside_messages": "sender ILIKE '%{b}%' OR recipient ILIKE '%{b}%'",
    "library_documents": "added_by ILIKE '%{b}%'",
}


def psql(db: str, sql: str) -> str:
    out = subprocess.run(["psql", "-d", db, "-v", "ON_ERROR_STOP=1", "-At", "-c", sql],
                         capture_output=True, text=True)
    if out.returncode:
        raise SystemExit(f"psql on {db} failed: {out.stderr.strip()}\n{sql}")
    return out.stdout


def tables_for(source: str, being: str) -> dict:
    rows = psql(source, """SELECT table_name, column_name FROM information_schema.columns
                            WHERE table_schema = 'public' AND column_name IN ('agent', 'agent_name')
                            ORDER BY table_name""").splitlines()
    found = {}
    for line in rows:
        table, column = line.split("|")
        n = int(psql(source, f'SELECT count(*) FROM public."{table}" WHERE "{column}" = \'{being}\'').strip())
        if n:
            found[table] = f'"{column}" = \'{being}\''
    for table, where in SHARED.items():
        found[table] = where.format(b=being)
    return found


def columns(source: str, table: str) -> list:
    rows = psql(source, f"""SELECT a.attname, format_type(a.atttypid, a.atttypmod) FROM pg_attribute a
                             WHERE a.attrelid = 'public."{table}"'::regclass AND a.attnum > 0 AND NOT a.attisdropped
                             ORDER BY a.attnum""").splitlines()
    return [tuple(r.split("|", 1)) for r in rows]


def digest(db: str, select: str) -> tuple:
    text = subprocess.run(["psql", "-d", db, "-v", "ON_ERROR_STOP=1", "-At", "-c",
                           f"COPY ({select}) TO STDOUT"], capture_output=True)
    if text.returncode:
        raise SystemExit(f"digest on {db} failed: {text.stderr.decode().strip()}")
    lines = sorted(text.stdout.splitlines())
    return len(lines), hashlib.sha256(b"\n".join(lines)).hexdigest()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("being")
    p.add_argument("--source", default="twitterbot")
    p.add_argument("--commit", required=True, help="the twitterbot commit the archive was written by")
    a = p.parse_args()
    store = a.being
    if psql(store, "SELECT to_regclass('twitterbot_import.manifest')").strip():
        raise SystemExit(f"{store} already has an import manifest; an import happens once")
    zones = {db: psql(db, "SHOW TimeZone").strip() for db in (a.source, store)}
    if len(set(zones.values())) != 1:
        raise SystemExit(f"time zones differ ({zones}); timestamps would copy as different text. Set the store's "
                         "TimeZone to the source's first.")
    psql(store, "CREATE EXTENSION IF NOT EXISTS vector; CREATE SCHEMA twitterbot_import")
    manifest = {"being": a.being, "source_database": a.source, "source_commit": a.commit,
                "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "tables": {}}
    for table, where in tables_for(a.source, a.being).items():
        cols = columns(a.source, table)
        names = ", ".join(f'"{c}"' for c, _ in cols)
        psql(store, f'CREATE TABLE twitterbot_import."{table}" ('
             + ", ".join(f'"{c}" {t}' for c, t in cols) + ")")
        select = f'SELECT {names} FROM public."{table}" WHERE {where}'
        src = subprocess.Popen(["psql", "-d", a.source, "-v", "ON_ERROR_STOP=1", "-c",
                                f"COPY ({select}) TO STDOUT"], stdout=subprocess.PIPE)
        dst = subprocess.run(["psql", "-d", store, "-v", "ON_ERROR_STOP=1", "-c",
                              f'COPY twitterbot_import."{table}" ({names}) FROM STDIN'], stdin=src.stdout,
                             capture_output=True, text=True)
        src.stdout.close()
        if src.wait() or dst.returncode:
            raise SystemExit(f"copy of {table} failed: {dst.stderr.strip()}")
        s_count, s_digest = digest(a.source, select)
        d_count, d_digest = digest(store, f'SELECT {names} FROM twitterbot_import."{table}"')
        if (s_count, s_digest) != (d_count, d_digest):
            raise SystemExit(f"{table}: source {s_count} rows {s_digest[:12]}, store {d_count} rows {d_digest[:12]}")
        manifest["tables"][table] = {"where": where, "rows": s_count, "sha256": s_digest}
        print(f"{table}: {s_count} rows, sha256 {s_digest[:16]}")
    manifest["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    body = json.dumps(manifest).replace("'", "''")
    psql(store, "CREATE TABLE twitterbot_import.manifest (body jsonb NOT NULL, written_at timestamptz NOT NULL "
         f"DEFAULT now()); INSERT INTO twitterbot_import.manifest (body) VALUES ('{body}')")
    psql(store, f'ALTER SCHEMA twitterbot_import OWNER TO "{store}"; '
         + "".join(f'ALTER TABLE twitterbot_import."{t}" OWNER TO "{store}"; ' for t in [*manifest["tables"], "manifest"]))
    print(json.dumps({k: v for k, v in manifest.items() if k != "tables"}), file=sys.stderr)


if __name__ == "__main__":
    main()
