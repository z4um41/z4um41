"""Isolated per-person ZAUM stack provisioner, key rotation, and 1-click self-host export."""
from __future__ import annotations

import io
import json
import os
import re
import secrets
import shutil
import subprocess
import tarfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from scripts.bootstrap import REPO_ROOT, bootstrap
from .store import HostStore

PERSON_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,24}$")
RESERVED_PERSON_IDS = frozenset({"postgres", "template0", "template1", "zaum", "synapse", "root"})


def validate_person_id(person_id: str) -> str:
    if not isinstance(person_id, str) or not PERSON_ID_RE.fullmatch(person_id) or person_id in RESERVED_PERSON_IDS:
        raise ValueError(
            "person_id must match ^[a-z][a-z0-9_]{1,24}$ and not be a reserved database identifier"
        )
    return person_id


class RuntimeDriver(Protocol):
    def start(self, person_id: str, compose_path: Path) -> None:
        ...

    def stop(self, person_id: str, compose_path: Path) -> None:
        ...


class DryRunRuntime:
    """In-memory runtime driver for offline verification without launching containers."""

    def __init__(self) -> None:
        self.events: list[tuple[str, str, Path]] = []

    def start(self, person_id: str, compose_path: Path) -> None:
        self.events.append(("start", person_id, compose_path))

    def stop(self, person_id: str, compose_path: Path) -> None:
        self.events.append(("stop", person_id, compose_path))


class DockerComposeRuntime:
    """Real container runtime driving isolated Docker Compose stacks per person."""

    def start(self, person_id: str, compose_path: Path) -> None:
        subprocess.run(
            ["docker", "compose", "-p", f"zaum_{person_id}", "-f", str(compose_path), "up", "-d"],
            check=True,
            capture_output=True,
            text=True,
        )

    def stop(self, person_id: str, compose_path: Path) -> None:
        subprocess.run(
            ["docker", "compose", "-p", f"zaum_{person_id}", "-f", str(compose_path), "down"],
            check=True,
            capture_output=True,
            text=True,
        )


def _isolated_compose_yaml(
    person_id: str,
    *,
    api_port: int,
    face_port: int,
    synapse_port: int,
    build_context: Path,
) -> str:
    net = f"zaum_net_{person_id}"
    syn_db = f"synapse_{person_id}"
    zaum_db = f"zaum_{person_id}"
    zaum_role = f"zaum_api_{person_id}"
    return f"""name: zaum_{person_id}
networks:
  {net}:
    driver: bridge

services:
  postgres:
    image: pgvector/pgvector:pg17
    networks: [{net}]
    environment:
      POSTGRES_HOST_AUTH_METHOD: trust
    volumes:
      - ./pgdata:/var/lib/postgresql/data
      - ./postgres/init-dbs.sql:/docker-entrypoint-initdb.d/01-init-dbs.sql:ro
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U postgres"]
      interval: 5s
      timeout: 3s
      retries: 10

  synapse:
    image: matrixdotorg/synapse:latest
    networks: [{net}]
    depends_on:
      postgres:
        condition: service_healthy
    environment:
      SYNAPSE_CONFIG_PATH: /data/homeserver.yaml
    volumes:
      - ./synapse:/data
    ports:
      - "{synapse_port}:8008"

  zaum-api:
    build: {build_context}
    networks: [{net}]
    depends_on:
      postgres:
        condition: service_healthy
      synapse:
        condition: service_started
    entrypoint: ["uvicorn", "api.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
    environment:
      ZAUM_API_CONFIG: /data/zaum-api-config.json
      ZAUM_INSTALLATION_CONFIG: /data/installation.json
      CREDENTIALS_DIRECTORY: /data/credentials
      ZAUM_WITNESS_DIR: /data/witness
      ZAUM_WITNESS_WRITER: daemon
      ZAUM_FACE_URL: http://localhost:{face_port}
    volumes:
      - ./:/data
    ports:
      - "{api_port}:8000"

  witness:
    build: {build_context}
    networks: [{net}]
    depends_on:
      postgres:
        condition: service_healthy
    entrypoint: ["python", "-m", "witness.daemon"]
    environment:
      ZAUM_MODELS_DSN: postgresql://{zaum_role}@postgres:5432/{zaum_db}
      ZAUM_WITNESS_DIR: /data/witness
    volumes:
      - ./:/data

  prime-inside:
    build: {build_context}
    networks: [{net}]
    depends_on:
      zaum-api:
        condition: service_started
    entrypoint: ["python", "-c", "import time; print('prime-inside ready for {person_id}', flush=True); time.sleep(3600)"]
    environment:
      ZAUM_API_URL: http://zaum-api:8000
      ZAUM_BEING: prime

  prime-outside:
    build: {build_context}
    networks: [{net}]
    depends_on:
      zaum-api:
        condition: service_started
    entrypoint: ["python", "-c", "from outsides.prime import PrimeOutside; print('prime-outside ready for {person_id}', flush=True)"]
    environment:
      ZAUM_API_URL: http://zaum-api:8000

  face-inside:
    build: {build_context}
    networks: [{net}]
    depends_on:
      zaum-api:
        condition: service_started
    entrypoint: ["python", "-c", "import time; print('face-inside ready for {person_id}', flush=True); time.sleep(3600)"]
    environment:
      ZAUM_API_URL: http://zaum-api:8000
      ZAUM_BEING: face

  face-outside:
    build: {build_context}
    networks: [{net}]
    depends_on:
      zaum-api:
        condition: service_started
    entrypoint: ["uvicorn", "outsides.face.app:create_face_app", "--factory", "--host", "0.0.0.0", "--port", "8090"]
    environment:
      ZAUM_VOICE_PIPELINE: mock
      ZAUM_API_URL: http://zaum-api:8000
    ports:
      - "{face_port}:8090"
"""


class PersonProvisioner:
    """Provisions, rotates credentials for, exports, and deprovisions isolated per-person stacks."""

    def __init__(
        self,
        root_dir: str | Path,
        store: HostStore,
        *,
        runtime: RuntimeDriver | None = None,
        base_domain: str = "zaum.local",
        build_context: Path = REPO_ROOT,
    ):
        self.root_dir = Path(root_dir)
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self.store = store
        self.runtime = runtime or DryRunRuntime()
        self.base_domain = base_domain
        self.build_context = Path(build_context)

    def provision_person(
        self,
        person_id: str,
        *,
        display_name: str,
        invited_by: str,
    ) -> dict[str, Any]:
        validate_person_id(person_id)
        if self.store.get_person(person_id) is not None:
            raise ValueError(f"Person {person_id!r} is already provisioned")

        api_port, face_port, synapse_port = self.store.allocate_ports()
        person_dir = self.root_dir / "people" / person_id
        person_dir.mkdir(parents=True, exist_ok=True)

        server_name = f"{person_id}.{self.base_domain}"
        api_origin = f"http://localhost:{api_port}"
        bootstrap(
            person_dir,
            postgres_host="postgres",
            postgres_port=5432,
            homeserver_url="http://synapse:8008",
            api_origin=api_origin,
            server_name=server_name,
        )

        # Enforce strictly isolated per-person DBs and roles
        syn_role = f"synapse_{person_id}"
        syn_db = f"synapse_{person_id}"
        zaum_role = f"zaum_api_{person_id}"
        zaum_db = f"zaum_{person_id}"

        init_sql = f"""-- Strictly isolated databases and roles for {person_id}
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{syn_role}') THEN
        CREATE ROLE {syn_role} LOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zaum_model_api') THEN
        CREATE ROLE zaum_model_api NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{zaum_role}') THEN
        CREATE ROLE {zaum_role} LOGIN;
    END IF;
END $$;
CREATE DATABASE {syn_db} OWNER {syn_role} ENCODING 'UTF8' TEMPLATE template0 LC_COLLATE 'C' LC_CTYPE 'C';
CREATE DATABASE {zaum_db} OWNER {zaum_role};
"""
        (person_dir / "postgres/init-dbs.sql").write_text(init_sql, encoding="utf-8")

        api_cfg_path = person_dir / "zaum-api-config.json"
        api_cfg = json.loads(api_cfg_path.read_text(encoding="utf-8"))
        api_cfg["models_dsn"] = f"postgresql://{zaum_role}@postgres:5432/{zaum_db}"
        api_cfg["origin"] = api_origin
        api_cfg_path.write_text(json.dumps(api_cfg, indent=2) + "\n", encoding="utf-8")

        homeserver_path = person_dir / "synapse/homeserver.yaml"
        hs_text = homeserver_path.read_text(encoding="utf-8")
        hs_text = hs_text.replace("    user: synapse\n", f"    user: {syn_role}\n")
        hs_text = hs_text.replace("    database: synapse\n", f"    database: {syn_db}\n")
        homeserver_path.write_text(hs_text, encoding="utf-8")

        compose_path = person_dir / "compose.yaml"
        compose_path.write_text(
            _isolated_compose_yaml(
                person_id,
                api_port=api_port,
                face_port=face_port,
                synapse_port=synapse_port,
                build_context=self.build_context,
            ),
            encoding="utf-8",
        )

        self.runtime.start(person_id, compose_path)
        now = datetime.now(timezone.utc).isoformat()
        return self.store.create_person(
            person_id=person_id,
            display_name=display_name,
            invited_by=invited_by,
            status="provisioned",
            data_dir=str(person_dir),
            api_port=api_port,
            face_port=face_port,
            synapse_port=synapse_port,
            created_at=now,
        )

    def rotate_owner_token(self, person_id: str) -> str:
        rec = self.store.get_person(person_id)
        if rec is None:
            raise KeyError(f"Unknown person {person_id!r}")
        token = secrets.token_urlsafe(32)
        tok_path = Path(rec["data_dir"]) / "credentials/owner-token"
        tok_path.write_text(token + "\n", encoding="utf-8")
        os.chmod(tok_path, 0o600)
        return token

    def export_self_host_bundle(self, person_id: str) -> bytes:
        """Package this person's complete isolated config, Witness store, and compose.yaml into a tar.gz archive."""
        rec = self.store.get_person(person_id)
        if rec is None:
            raise KeyError(f"Unknown person {person_id!r}")
        person_dir = Path(rec["data_dir"])
        readme = f"""# ZAUM Self-Host Export ({person_id})

This archive contains your completely isolated ZAUM stack (`compose.yaml`, `postgres/init-dbs.sql`,
`synapse/`, `zaum-api-config.json`, `installation.json`, `credentials/`, and `witness/`).

To move off hosted infrastructure onto your own machine:

1. Extract this tarball into a fresh directory.
2. Run `docker compose up -d` inside that directory.
3. Access your Owner Console at `http://localhost:{rec['api_port']}/` using your `credentials/owner-token`.
4. Access your Voice & Web Face at `http://localhost:{rec['face_port']}/`.
"""
        buf = io.BytesIO()
        include_paths = (
            "compose.yaml",
            "installation.json",
            "zaum-api-config.json",
            "postgres/init-dbs.sql",
            "synapse/homeserver.yaml",
            "synapse/appservice-zaum.yaml",
        )
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            for rel in include_paths:
                fp = person_dir / rel
                if fp.is_file():
                    tar.add(fp, arcname=f"zaum-{person_id}/{rel}")
            for sub in ("credentials", "witness"):
                sub_dir = person_dir / sub
                if sub_dir.is_dir():
                    for item in sorted(sub_dir.rglob("*")):
                        if item.is_file():
                            tar.add(item, arcname=f"zaum-{person_id}/{item.relative_to(person_dir)}")
            info = tarfile.TarInfo(name=f"zaum-{person_id}/README-SELFHOST.md")
            data = readme.encode("utf-8")
            info.size = len(data)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
        return buf.getvalue()

    def deprovision_person(self, person_id: str, *, purge_data: bool = False) -> dict[str, Any]:
        rec = self.store.get_person(person_id)
        if rec is None:
            raise KeyError(f"Unknown person {person_id!r}")
        person_dir = Path(rec["data_dir"])
        compose_path = person_dir / "compose.yaml"
        if compose_path.is_file():
            self.runtime.stop(person_id, compose_path)
        self.store.update_status(person_id, "deprovisioned")
        if purge_data and person_dir.exists():
            shutil.rmtree(person_dir)
        return {"person_id": person_id, "status": "deprovisioned", "purged": purge_data}
