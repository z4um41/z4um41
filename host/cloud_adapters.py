"""Cloud-agnostic deployment adapters for On-Prem/Home, AWS, and GCP."""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import os
from typing import Any, Callable, Literal, Mapping, Protocol

DeploymentTarget = Literal["onprem", "aws", "gcp"]
VALID_TARGETS: frozenset[str] = frozenset({"onprem", "aws", "gcp"})


class CloudAdapterError(ValueError):
    """Raised when cloud adapter configuration is invalid or missing."""


@dataclass(frozen=True)
class TargetParity:
    target: DeploymentTarget
    compute: str
    database: str
    document_store: str
    task_queue: str
    secrets: str
    inference: str
    auth_proxy: str


PARITY_MATRIX: dict[DeploymentTarget, TargetParity] = {
    "onprem": TargetParity(
        target="onprem",
        compute="Docker Compose / systemd / k3s",
        database="PostgreSQL 16 + pgvector",
        document_store="PostgreSQL JSONB / SQLite",
        task_queue="PostgreSQL FOR UPDATE SKIP LOCKED",
        secrets="0600 .env / Vault / SOPS",
        inference="Anthropic / OpenAI / Ollama / vLLM",
        auth_proxy="Tailscale / Caddy + OIDC",
    ),
    "aws": TargetParity(
        target="aws",
        compute="ECS Fargate / App Runner / EKS",
        database="Amazon RDS / Aurora PostgreSQL (pgvector)",
        document_store="DynamoDB or RDS PostgreSQL JSONB",
        task_queue="Amazon SQS or RDS SKIP LOCKED",
        secrets="AWS Secrets Manager / SSM Parameter Store",
        inference="Amazon Bedrock (Claude) / Anthropic API",
        auth_proxy="ALB + OIDC / Cognito / Tailscale",
    ),
    "gcp": TargetParity(
        target="gcp",
        compute="Cloud Run / GKE",
        database="Cloud SQL PostgreSQL (pgvector)",
        document_store="Firestore or Cloud SQL JSONB",
        task_queue="Cloud Tasks or Cloud SQL SKIP LOCKED",
        secrets="GCP Secret Manager",
        inference="Vertex AI (Claude)",
        auth_proxy="Identity-Aware Proxy (IAP)",
    ),
}


class SecretProvider(Protocol):
    def get_secret(self, name: str) -> str | None:
        ...


class TaskQueue(Protocol):
    def enqueue(self, topic: str, payload: Mapping[str, Any]) -> str:
        ...

    def pop(self, topic: str) -> dict[str, Any] | None:
        ...


class DocumentStore(Protocol):
    def put(self, collection: str, doc_id: str, data: Mapping[str, Any]) -> None:
        ...

    def get(self, collection: str, doc_id: str) -> dict[str, Any] | None:
        ...

    def delete(self, collection: str, doc_id: str) -> bool:
        ...


class EnvSecretProvider:
    """Zero-lock-in secret provider reading from environment (populated by .env, AWS SM, or GCP SM)."""

    def __init__(self, env: Mapping[str, str] | None = None, *, prefix: str = "") -> None:
        self._env = env if env is not None else os.environ
        self._prefix = prefix

    def get_secret(self, name: str) -> str | None:
        val = self._env.get(f"{self._prefix}{name}", "").strip()
        return val or None


class GCPSecretProvider:
    """Keyless GCP Secret Manager provider using ADC / GCE Metadata Server / OIDC (zero static keys)."""

    def __init__(
        self,
        project_id: str,
        *,
        prefix: str = "",
        version: str = "latest",
        token_provider: Callable[[], str] | None = None,
        http_get: Callable[[str, dict[str, str]], tuple[int, dict[str, Any]]] | None = None,
    ) -> None:
        if not project_id.strip():
            raise CloudAdapterError("GCPSecretProvider requires a non-empty project_id")
        self._project_id = project_id.strip()
        self._prefix = prefix
        self._version = version
        self._token_provider = token_provider
        self._http_get = http_get
        self._cache: dict[str, str | None] = {}

    @staticmethod
    def _normalize_secret_id(name: str) -> str:
        return name.strip().lower().replace("_", "-")

    def _access_token(self) -> str:
        if self._token_provider is not None:
            return self._token_provider()
        import google.auth
        from google.auth.transport.requests import Request as GoogleAuthRequest

        creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        creds.refresh(GoogleAuthRequest())
        if not creds.token:
            raise CloudAdapterError("ADC returned an empty access token")
        return str(creds.token)

    def _fetch_json(self, url: str, headers: dict[str, str]) -> tuple[int, dict[str, Any]]:
        if self._http_get is not None:
            return self._http_get(url, headers)
        import httpx

        resp = httpx.get(url, headers=headers, timeout=10.0)
        return resp.status_code, (resp.json() if resp.content else {})

    def get_secret(self, name: str) -> str | None:
        secret_id = f"{self._prefix}{self._normalize_secret_id(name)}"
        if secret_id in self._cache:
            return self._cache[secret_id]
        url = (
            f"https://secretmanager.googleapis.com/v1/projects/{self._project_id}"
            f"/secrets/{secret_id}/versions/{self._version}:access"
        )
        token = self._access_token()
        status, body = self._fetch_json(url, {"Authorization": f"Bearer {token}"})
        if status == 404:
            self._cache[secret_id] = None
            return None
        if status != 200:
            raise CloudAdapterError(f"Secret Manager returned HTTP {status} for {secret_id}")
        raw_b64 = (body.get("payload") or {}).get("data", "")
        val = base64.b64decode(raw_b64).decode("utf-8").strip() if raw_b64 else ""
        result = val or None
        self._cache[secret_id] = result
        return result


class LocalTaskQueue:
    """In-process FIFO task queue mirroring Postgres SKIP LOCKED / SQS / Cloud Tasks."""

    def __init__(self) -> None:
        self._queues: dict[str, list[dict[str, Any]]] = {}
        self._seq = 0

    def enqueue(self, topic: str, payload: Mapping[str, Any]) -> str:
        self._seq += 1
        task_id = f"task-{self._seq:06d}"
        self._queues.setdefault(topic, []).append({"task_id": task_id, "payload": dict(payload)})
        return task_id

    def pop(self, topic: str) -> dict[str, Any] | None:
        items = self._queues.get(topic)
        if not items:
            return None
        return items.pop(0)


class LocalDocumentStore:
    """In-memory document store mirroring Postgres JSONB / DynamoDB / Firestore."""

    def __init__(self) -> None:
        self._cols: dict[str, dict[str, dict[str, Any]]] = {}

    def put(self, collection: str, doc_id: str, data: Mapping[str, Any]) -> None:
        self._cols.setdefault(collection, {})[doc_id] = dict(data)

    def get(self, collection: str, doc_id: str) -> dict[str, Any] | None:
        doc = self._cols.get(collection, {}).get(doc_id)
        return dict(doc) if doc is not None else None

    def delete(self, collection: str, doc_id: str) -> bool:
        col = self._cols.get(collection)
        if col is None or doc_id not in col:
            return False
        del col[doc_id]
        return True


@dataclass(frozen=True)
class DeploymentBundle:
    target: DeploymentTarget
    parity: TargetParity
    database_url: str
    matrix_url: str
    secrets: SecretProvider
    queue: TaskQueue
    docs: DocumentStore
    region: str = "local"


def resolve_deployment_target(env: Mapping[str, str] | None = None) -> DeploymentTarget:
    source = env if env is not None else os.environ
    raw = source.get("ZAUM_DEPLOYMENT_TARGET", "onprem").strip().lower() or "onprem"
    if raw not in VALID_TARGETS:
        raise CloudAdapterError(
            f"Unsupported ZAUM_DEPLOYMENT_TARGET '{raw}'; expected one of {sorted(VALID_TARGETS)}"
        )
    return raw  # type: ignore[return-value]


def create_deployment_bundle(env: Mapping[str, str] | None = None) -> DeploymentBundle:
    """Construct a cloud-agnostic deployment bundle from standard environment variables."""
    source = env if env is not None else os.environ
    target = resolve_deployment_target(source)
    database_url = source.get("DATABASE_URL", "postgresql://zaum:zaum@localhost:5432/zaum").strip()
    matrix_url = source.get("MATRIX_URL", "http://localhost:8008").strip()
    if target == "aws":
        region = source.get("AWS_REGION", source.get("AWS_DEFAULT_REGION", "us-east-1")).strip()
    elif target == "gcp":
        region = source.get("GOOGLE_CLOUD_REGION", source.get("REGION", "us-central1")).strip()
    else:
        region = source.get("ZAUM_REGION", "local").strip() or "local"

    return DeploymentBundle(
        target=target,
        parity=PARITY_MATRIX[target],
        database_url=database_url,
        matrix_url=matrix_url,
        secrets=EnvSecretProvider(source),
        queue=LocalTaskQueue(),
        docs=LocalDocumentStore(),
        region=region,
    )
