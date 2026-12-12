"""Tests for idempotent turnkey bootstrap and schema migration generation."""
import asyncio
import json
import shutil

import pytest

from rehearsal.cluster import Cluster
from scripts.bootstrap import bootstrap
from scripts.migrate import migrate


def test_bootstrap_is_idempotent_and_generates_complete_local_stack(tmp_path):
    data_dir = tmp_path / "zaum-data"
    first = bootstrap(data_dir)
    assert len(first["created"]) >= 12
    assert (data_dir / "credentials/outside-jwt.key").is_file()
    assert (data_dir / "credentials/outside-jwt.pub").is_file()
    assert (data_dir / "credentials/custody-key").is_file()
    assert (data_dir / "credentials/owner-token").is_file()
    assert (data_dir / "synapse/homeserver.yaml").is_file()
    assert (data_dir / "synapse/appservice-zaum.yaml").is_file()
    assert (data_dir / "postgres/init-dbs.sql").is_file()
    assert (data_dir / "installation.json").is_file()
    assert (data_dir / "fit_profiles.json").is_file()
    assert (data_dir / "zaum-api-config.json").is_file()

    cfg = json.loads((data_dir / "zaum-api-config.json").read_text(encoding="utf-8"))
    assert cfg["owner_auth_mode"] == "bearer_token"
    assert cfg["outside_identity"]["verifier"] == "local_jwt"
    assert cfg["allow_insecure_local_homeserver"] is True

    key_before = (data_dir / "credentials/outside-jwt.key").read_bytes()
    custody_before = (data_dir / "credentials/custody-key").read_bytes()
    owner_before = (data_dir / "credentials/owner-token").read_bytes()

    # Running a second time preserves all keys and tokens untouched
    second = bootstrap(data_dir)
    assert second["created"] == []
    assert (data_dir / "credentials/outside-jwt.key").read_bytes() == key_before
    assert (data_dir / "credentials/custody-key").read_bytes() == custody_before
    assert (data_dir / "credentials/owner-token").read_bytes() == owner_before
    assert cfg["witness_dir"] == str(data_dir / "witness")
    homeserver_cfg = (data_dir / "synapse/homeserver.yaml").read_text(encoding="utf-8")
    assert 'media_store_path: "/data/media_store"' in homeserver_cfg
    assert (data_dir / "synapse/media_store").is_dir()


@pytest.mark.skipif(not all(shutil.which(x) for x in ("initdb", "pg_ctl", "psql")), reason="Postgres tools required")
def test_migrate_is_idempotent_against_fresh_zaum_database():
    c = Cluster()
    try:
        c.psql("CREATE ROLE zaum_models LOGIN; CREATE DATABASE zaum OWNER zaum_models;", single=False)
        dsn = c.dsn("postgres", "zaum")
        first = asyncio.run(migrate(dsn))
        assert "001_models" in first["applied"]
        assert "018_soma_observations" in first["applied"]
        assert first["skipped"] == []

        second = asyncio.run(migrate(dsn))
        assert second["applied"] == []
        assert len(second["skipped"]) == len(first["applied"])
    finally:
        c.stop()
