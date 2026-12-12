"""Idempotent turnkey bootstrap generator for ZAUM Open (`docker compose up`)."""
from __future__ import annotations

import argparse
import base64
import json
import os
import secrets
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

REPO_ROOT = Path(__file__).resolve().parents[1]


def _write_if_missing(path: Path, content: str | bytes, mode: int | None = None) -> bool:
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")
    if mode is not None:
        os.chmod(path, mode)
    return True


def bootstrap(
    data_dir: Path,
    *,
    postgres_host: str = "postgres",
    postgres_port: int = 5432,
    homeserver_url: str = "http://synapse:8008",
    api_origin: str = "http://localhost:8000",
    server_name: str = "zaum.local",
) -> dict[str, object]:
    """Generate clean local keys, tokens, Synapse config, SQL init, and Zaum API config idempotently."""
    data_dir = Path(data_dir)
    creds = data_dir / "credentials"
    synapse_dir = data_dir / "synapse"
    pg_dir = data_dir / "postgres"
    witness_dir = data_dir / "witness"
    for d in (creds, synapse_dir, pg_dir, witness_dir):
        d.mkdir(parents=True, exist_ok=True)

    created: list[str] = []

    # 1. Local Ed25519 JWT-SVID keypair for outsides
    priv_path = creds / "outside-jwt.key"
    pub_path = creds / "outside-jwt.pub"
    if not priv_path.exists() or not pub_path.exists():
        priv = Ed25519PrivateKey.generate()
        priv_pem = priv.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        pub_pem = priv.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        priv_path.write_bytes(priv_pem)
        os.chmod(priv_path, 0o600)
        pub_path.write_bytes(pub_pem)
        created.extend(["credentials/outside-jwt.key", "credentials/outside-jwt.pub"])

    # 2. Custody AES-256-GCM 32-byte key + Synapse/Owner tokens
    if _write_if_missing(creds / "custody-key", base64.b64encode(os.urandom(32)).decode("ascii") + "\n", 0o600):
        created.append("credentials/custody-key")
    for tok_name in ("as-token", "hs-token", "owner-token", "synapse-reg-secret"):
        if _write_if_missing(creds / tok_name, secrets.token_urlsafe(32) + "\n", 0o600):
            created.append(f"credentials/{tok_name}")

    # Stub optional provider credential files cleanly (empty unless operator populates)
    for opt in ("huggingface", "elevenlabs"):
        if _write_if_missing(creds / opt, "", 0o600):
            created.append(f"credentials/{opt}")

    as_token = (creds / "as-token").read_text(encoding="utf-8").strip()
    hs_token = (creds / "hs-token").read_text(encoding="utf-8").strip()
    reg_secret = (creds / "synapse-reg-secret").read_text(encoding="utf-8").strip()

    # 3. Synapse homeserver + AS registration YAML (2 logical DBs on 1 Postgres instance: synapse + zaum)
    appservice_yaml = f"""id: zaum
url: null
as_token: "{as_token}"
hs_token: "{hs_token}"
sender_localpart: "zaum-as"
rate_limited: false
namespaces:
  users:
    - exclusive: true
      regex: "@zaum-.*:{server_name}"
  rooms: []
  aliases: []
"""
    if _write_if_missing(synapse_dir / "appservice-zaum.yaml", appservice_yaml, 0o644):
        created.append("synapse/appservice-zaum.yaml")

    homeserver_yaml = f"""server_name: "{server_name}"
pid_file: /data/homeserver.pid
listeners:
  - port: 8008
    tls: false
    type: http
    x_forwarded: true
    resources:
      - names: [client, federation]
        compress: false
database:
  name: psycopg2
  args:
    user: synapse
    password: ""
    database: synapse
    host: {postgres_host}
    port: {postgres_port}
    cp_min: 2
    cp_max: 10
report_stats: false
enable_registration: false
registration_shared_secret: "{reg_secret}"
macaroon_secret_key: "{secrets.token_urlsafe(32)}"
form_secret: "{secrets.token_urlsafe(32)}"
signing_key_path: "/data/{server_name}.signing.key"
media_store_path: "/data/media_store"
uploads_path: "/data/uploads"
app_service_config_files:
  - /data/appservice-zaum.yaml
suppress_key_server_warning: true
"""
    if _write_if_missing(synapse_dir / "homeserver.yaml", homeserver_yaml, 0o644):
        created.append("synapse/homeserver.yaml")
    for sub in ("media_store", "uploads"):
        subdir = synapse_dir / sub
        subdir.mkdir(parents=True, exist_ok=True)
        os.chmod(subdir, 0o777)
    os.chmod(synapse_dir, 0o777)

    # 4. Postgres initialization SQL (2 isolated DBs on 1 Postgres instance: synapse + zaum)
    init_sql = """-- Creates 2 logical databases on 1 PostgreSQL instance: synapse (Matrix) and zaum (API & Model ledger).
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'synapse') THEN
        CREATE ROLE synapse LOGIN;
    END IF;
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
CREATE DATABASE synapse OWNER synapse ENCODING 'UTF8' TEMPLATE template0 LC_COLLATE 'C' LC_CTYPE 'C';
CREATE DATABASE zaum OWNER zaum_models;
"""
    if _write_if_missing(pg_dir / "init-dbs.sql", init_sql, 0o644):
        created.append("postgres/init-dbs.sql")

    # 5. installation.json + fit_profiles.json + zaum-api-config.json
    fit_profiles_path = data_dir / "fit_profiles.json"
    if _write_if_missing(fit_profiles_path, "{}\n"):
        created.append("fit_profiles.json")
    example_inst = json.loads((REPO_ROOT / "installation.example.json").read_text(encoding="utf-8"))
    example_inst["center"]["matrix_id"] = f"@owner:{server_name}"
    example_inst["model_api"]["fit_profiles"] = str(fit_profiles_path)
    example_inst["memory"]["homeserver"] = homeserver_url
    example_inst["memory"]["matrix_id"] = f"@memory:{server_name}"
    if _write_if_missing(data_dir / "installation.json", json.dumps(example_inst, indent=2) + "\n"):
        created.append("installation.json")

    api_cfg = {
        "origin": api_origin,
        "pool_size": 10,
        "models_dsn": f"postgresql://zaum_api@{postgres_host}:{postgres_port}/zaum",
        "homeserver": homeserver_url,
        "allow_insecure_local_homeserver": True,
        "owner_auth_mode": "bearer_token",
        "owner_login": f"owner@{server_name}",
        "owner_nodes": [],
        "identity_timeout_s": 5.0,
        "witness_dir": str(witness_dir),
        "funding_notices": {"poll_seconds": 15, "retry_seconds": 5, "timeout_s": 10},
        "status": {"recent_limit": 20, "timeout_s": 10.0},
        "provisioner": {"socket": "/run/zaum/provisioner.sock", "timeout_s": 10.0},
        "dialogue": {"timeout_s": 10.0, "page_size": 50, "poll_interval_s": 0.5, "max_wait_s": 30.0},
        "outside_identity": {
            "verifier": "local_jwt",
            "issuer": server_name,
            "trust_domain": server_name,
            "audience": "zaum-api",
            "max_remaining_s": 300,
            "timeout_s": 5.0,
        },
    }
    if _write_if_missing(data_dir / "zaum-api-config.json", json.dumps(api_cfg, indent=2) + "\n"):
        created.append("zaum-api-config.json")

    return {"data_dir": str(data_dir), "created": created}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bootstrap local ZAUM Open configuration and keys.")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(os.environ.get("ZAUM_DATA_DIR", str(REPO_ROOT / ".zaum-data"))),
    )
    parser.add_argument("--postgres-host", default=os.environ.get("ZAUM_POSTGRES_HOST", "postgres"))
    parser.add_argument("--postgres-port", type=int, default=int(os.environ.get("ZAUM_POSTGRES_PORT", "5432")))
    parser.add_argument("--homeserver-url", default=os.environ.get("ZAUM_HOMESERVER_URL", "http://synapse:8008"))
    parser.add_argument("--api-origin", default=os.environ.get("ZAUM_API_ORIGIN", "http://localhost:8000"))
    parser.add_argument("--server-name", default=os.environ.get("ZAUM_SERVER_NAME", "zaum.local"))
    args = parser.parse_args(argv)
    res = bootstrap(
        args.data_dir,
        postgres_host=args.postgres_host,
        postgres_port=args.postgres_port,
        homeserver_url=args.homeserver_url,
        api_origin=args.api_origin,
        server_name=args.server_name,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
