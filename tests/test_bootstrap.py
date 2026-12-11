"""Tests for idempotent turnkey bootstrap generation."""
import json

from scripts.bootstrap import bootstrap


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
