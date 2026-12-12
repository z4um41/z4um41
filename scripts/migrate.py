"""Idempotent PostgreSQL schema migration runner for local and containerized ZAUM stacks."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
from pathlib import Path

import asyncpg

REPO_ROOT = Path(__file__).resolve().parents[1]
LEGACY_MULTI_DB_MIGRATIONS = frozenset({"002_context_memory", "003_brokered_tools", "004_status"})

_LEADING_BEGIN_RE = re.compile(r"\A((?:\s*--[^\n]*\n|\s*\n)*)\s*BEGIN\s*;\s*", re.IGNORECASE)
_TRAILING_COMMIT_RE = re.compile(r"\s*COMMIT\s*;(?:\s*--[^\n]*\n|\s)*\Z", re.IGNORECASE)


def _applied_as(sql: str, path: Path, default: str) -> str:
    match = re.search(r"Applied as (\w+)", sql[:2000])
    return match.group(1) if match else default


def _prepare_sql(sql: str, db_name: str, pg_major: int) -> str:
    cleaned = _LEADING_BEGIN_RE.sub(r"\1", sql, count=1)
    cleaned = _TRAILING_COMMIT_RE.sub("\n", cleaned, count=1)
    if pg_major < 16:
        cleaned = cleaned.replace(" WITH INHERIT FALSE, SET TRUE", "")
    if db_name != "zaum_models":
        cleaned = cleaned.replace("GRANT CONNECT ON DATABASE zaum_models TO", f"GRANT CONNECT ON DATABASE {db_name} TO")
    return cleaned


def _migration_plan() -> list[tuple[Path, str]]:
    plan: list[tuple[Path, str]] = []
    for path in sorted((REPO_ROOT / "apis/model/db").glob("[0-9][0-9][0-9]_*.sql")):
        sql = path.read_text(encoding="utf-8")
        plan.append((path, _applied_as(sql, path, "zaum_models")))
    for path in sorted((REPO_ROOT / "api/db").glob("[0-9][0-9][0-9]_*.sql")):
        if path.stem in LEGACY_MULTI_DB_MIGRATIONS:
            continue
        sql = path.read_text(encoding="utf-8")
        plan.append((path, _applied_as(sql, path, "postgres")))
    return plan


async def _ensure_prerequisites(conn: asyncpg.Connection, db_name: str) -> None:
    await conn.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zaum_models') THEN
                CREATE ROLE zaum_models LOGIN;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zaum_model_api') THEN
                CREATE ROLE zaum_model_api NOLOGIN;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zaum_memory_service') THEN
                CREATE ROLE zaum_memory_service NOLOGIN;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zaum_memory') THEN
                CREATE ROLE zaum_memory LOGIN NOINHERIT;
            END IF;
        END $$;
        """
    )
    await conn.execute("CREATE SCHEMA IF NOT EXISTS model_catalog AUTHORIZATION zaum_models;")
    await conn.execute("CREATE SCHEMA IF NOT EXISTS history AUTHORIZATION zaum_models;")
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS model_catalog.model_pricing_compat (
            id bigint PRIMARY KEY,
            inference_provider text,
            model_provider text,
            model text,
            serving_provider text,
            input_cost_per_1m numeric,
            output_cost_per_1m numeric,
            context_length integer,
            last_updated timestamptz,
            is_active boolean
        );
        ALTER TABLE model_catalog.model_pricing_compat OWNER TO zaum_models;
        GRANT USAGE ON SCHEMA model_catalog TO zaum_model_api;
        GRANT SELECT ON model_catalog.model_pricing_compat TO zaum_model_api;
        """
    )
    if db_name != "postgres":
        await conn.execute(f"ALTER DATABASE {db_name} OWNER TO zaum_models;")


async def migrate(dsn: str) -> dict[str, list[str]]:
    conn = await asyncpg.connect(dsn)
    try:
        db_name = await conn.fetchval("SELECT current_database()")
        pg_major = int(await conn.fetchval("SHOW server_version_num")) // 10000
        await _ensure_prerequisites(conn, db_name)
        has_ledger = await conn.fetchval("SELECT to_regclass('models.migrations') IS NOT NULL")
        if has_ledger:
            applied = {r["name"] for r in await conn.fetch("SELECT name FROM models.migrations")}
        else:
            applied = set()

        executed: list[str] = []
        skipped: list[str] = []
        for path, role in _migration_plan():
            name = path.stem
            if name in applied:
                skipped.append(name)
                continue
            sql = _prepare_sql(path.read_text(encoding="utf-8"), db_name, pg_major)
            async with conn.transaction():
                if role != "postgres":
                    await conn.execute(f"SET LOCAL ROLE {role};")
                await conn.execute(sql)
                if role != "postgres":
                    await conn.execute("RESET ROLE;")
                await conn.execute(
                    "INSERT INTO models.migrations(name) VALUES ($1) ON CONFLICT (name) DO NOTHING;",
                    name,
                )
            applied.add(name)
            executed.append(name)
        return {"database": db_name, "applied": executed, "skipped": skipped}
    finally:
        await conn.close()


def _default_dsn() -> str:
    if dsn := os.environ.get("ZAUM_ADMIN_DSN"):
        return dsn
    host = os.environ.get("ZAUM_POSTGRES_HOST", "postgres")
    port = os.environ.get("ZAUM_POSTGRES_PORT", "5432")
    db = os.environ.get("ZAUM_DB_NAME", "zaum")
    user = os.environ.get("ZAUM_POSTGRES_ADMIN_USER", "postgres")
    return f"postgresql://{user}@{host}:{port}/{db}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply ZAUM PostgreSQL schema migrations idempotently.")
    parser.add_argument("--dsn", default=_default_dsn())
    args = parser.parse_args(argv)
    result = asyncio.run(migrate(args.dsn))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
