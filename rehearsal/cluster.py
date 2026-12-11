"""A disposable PostgreSQL cluster for a local rehearsal (scripted-mock-tools 1.4).

It lives in a temporary directory, listens only on a private Unix socket (TCP off), and is removed afterwards. It
gets the model API's database (zaum_models, migrations 001 onward) and one being's store (beings/<being>/db, 000
onward), each applied as the role its header names, so the production grants and row security are the ones the
rehearsal runs under. Nothing here contacts a host other than this machine.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INITDB, PG_CTL, PSQL = shutil.which("initdb"), shutil.which("pg_ctl"), shutil.which("psql")


class Cluster:
    def __init__(self) -> None:
        if not (INITDB and PG_CTL and PSQL):
            raise RuntimeError("a local rehearsal needs PostgreSQL's initdb, pg_ctl and psql on PATH")
        self.dir = Path(tempfile.mkdtemp(prefix="zaum-rehearsal-"))
        self.started = False
        try:
            self.sock = self.dir / "sock"
            self.sock.mkdir()
            data = self.dir / "data"
            _run([INITDB, "-D", str(data), "-U", "postgres", "--auth=trust", "-E", "UTF8"], "initdb")
            _run([PG_CTL, "-D", str(data), "-l", str(self.dir / "log"), "-w", "start", "-o",
                  f"-c listen_addresses='' -c unix_socket_directories='{self.sock}'"], "pg_ctl start")
            self.started = True
        except BaseException:
            self.stop()  # a cluster that failed to start leaves nothing behind
            raise

    def dsn(self, user: str, database: str) -> str:
        return f"postgresql://{user}@/{database}?host={self.sock}"

    def psql(self, sql: str, user: str = "postgres", database: str = "postgres", single: bool = True) -> str:
        args = [PSQL, "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-h", str(self.sock), "-U", user, "-d", database]
        if single:
            args.append("--single-transaction")
        done = subprocess.run(args, input=sql, text=True, capture_output=True)
        if done.returncode != 0:
            raise RuntimeError(f"psql as {user} on {database} failed: {done.stderr.strip()}")
        return done.stdout

    def server_version(self) -> int:
        return int(self.psql("SHOW server_version_num").strip()) // 10000

    def models(self) -> None:
        """zaum_models with every model API migration, as on primary-host."""
        self.psql("CREATE ROLE zaum_models LOGIN; CREATE ROLE zaum_model_api LOGIN; "
                  "CREATE ROLE zaum_memory_service LOGIN; CREATE ROLE zaum_memory LOGIN;")
        self.psql("CREATE DATABASE zaum_models OWNER zaum_models", single=False)
        self.psql("CREATE SCHEMA model_catalog; CREATE SCHEMA history; "
                  "CREATE TABLE model_catalog.model_pricing_compat (id bigint PRIMARY KEY, inference_provider text, "
                  "model_provider text, model text, serving_provider text, input_cost_per_1m numeric, "
                  "output_cost_per_1m numeric, context_length integer, last_updated timestamptz, is_active boolean); "
                  "GRANT USAGE ON SCHEMA model_catalog TO zaum_model_api; "
                  "GRANT SELECT ON model_catalog.model_pricing_compat TO zaum_model_api;",
                  user="zaum_models", database="zaum_models")
        for path in sorted((ROOT / "apis/model/db").glob("[0-9][0-9][0-9]_*.sql")):
            sql = path.read_text(encoding="utf-8")
            user = _applied_as(sql, path)
            if user == "postgres" and self.server_version() < 16:
                sql = sql.replace(" WITH INHERIT FALSE, SET TRUE", "")  # 16-only role option; primary-host runs 16
            self.psql(sql, user=user, database="zaum_models")

    def being(self, being: str) -> None:
        """The being's store, every migration in order, each as the role its header names."""
        for path in sorted((ROOT / "beings" / being / "db").glob("[0-9][0-9][0-9]_*.sql")):
            sql = path.read_text(encoding="utf-8")
            user = _applied_as(sql, path)
            if self.server_version() < 16:
                sql = sql.replace(" WITH INHERIT FALSE, SET TRUE", "")
            birth = path.name.startswith("000_")
            # The birth file creates the database, which cannot run inside a transaction.
            self.psql(sql, user=user, database="postgres" if birth else being, single=not birth)

    def stop(self) -> None:
        """Stops the server if one is running, then removes the directory. If the stop fails, the directory and the
        server's pid file stay, so a server that may still be running keeps its data and can be stopped by hand."""
        # A start that failed may still have launched the server (a -w wait that timed out, say), so the server's
        # own pid file, not whether start returned, decides whether there is one to stop.
        if (self.dir / "data" / "postmaster.pid").exists():
            _run([PG_CTL, "-D", str(self.dir / "data"), "-m", "immediate", "-w", "stop"],
                 f"pg_ctl stop (the cluster stays at {self.dir})")
        self.started = False
        if self.dir.exists():
            shutil.rmtree(self.dir)


def _run(args: list, what: str) -> None:
    done = subprocess.run(args, capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(f"{what} failed ({done.returncode}): {(done.stderr or done.stdout).strip()}")


def _applied_as(sql: str, path: Path) -> str:
    match = re.search(r"Applied as (\w+)", sql[:2000])
    if not match:
        raise ValueError(f"{path} does not say which role applies it")
    return match.group(1)
