"""Tests for cloud-agnostic deployment adapters (On-Prem, AWS, GCP)."""
from __future__ import annotations

import base64
import pytest

from host.cloud_adapters import (
    CloudAdapterError,
    GCPSecretProvider,
    PARITY_MATRIX,
    create_deployment_bundle,
    resolve_deployment_target,
)


def test_resolve_targets_and_parity_matrix():
    assert resolve_deployment_target({}) == "onprem"
    assert resolve_deployment_target({"ZAUM_DEPLOYMENT_TARGET": "aws"}) == "aws"
    assert resolve_deployment_target({"ZAUM_DEPLOYMENT_TARGET": "gcp"}) == "gcp"
    with pytest.raises(CloudAdapterError):
        resolve_deployment_target({"ZAUM_DEPLOYMENT_TARGET": "unknown-cloud"})

    assert "RDS" in PARITY_MATRIX["aws"].database
    assert "pgvector" in PARITY_MATRIX["onprem"].database
    assert "Cloud SQL" in PARITY_MATRIX["gcp"].database


def test_create_bundle_onprem_aws_gcp():
    onprem = create_deployment_bundle({"ZAUM_SLACK_BOT_TOKEN": "xoxb-local"})
    assert onprem.target == "onprem"
    assert onprem.region == "local"
    assert onprem.secrets.get_secret("ZAUM_SLACK_BOT_TOKEN") == "xoxb-local"

    tid = onprem.queue.enqueue("matrix_index", {"event": "$ev1"})
    assert tid.startswith("task-")
    item = onprem.queue.pop("matrix_index")
    assert item is not None and item["payload"]["event"] == "$ev1"
    assert onprem.queue.pop("matrix_index") is None

    onprem.docs.put("link_rules", "r1", {"host": "github.com"})
    assert onprem.docs.get("link_rules", "r1") == {"host": "github.com"}
    assert onprem.docs.delete("link_rules", "r1") is True
    assert onprem.docs.get("link_rules", "r1") is None

    aws = create_deployment_bundle({
        "ZAUM_DEPLOYMENT_TARGET": "aws",
        "AWS_REGION": "us-west-2",
        "DATABASE_URL": "postgresql://zaum@rds.internal:5432/zaum",
    })
    assert aws.target == "aws"
    assert aws.region == "us-west-2"
    assert "Bedrock" in aws.parity.inference


def test_gcp_secret_provider_keyless_adc_and_caching():
    calls: list[tuple[str, dict[str, str]]] = []

    def fake_get(url: str, headers: dict[str, str]):
        calls.append((url, headers))
        if url.endswith("/secrets/anthropic-api-key/versions/latest:access"):
            return 200, {"payload": {"data": base64.b64encode(b"sk-ant-test\n").decode("ascii")}}
        return 404, {}

    provider = GCPSecretProvider(
        "demo-project-123",
        token_provider=lambda: "oidc-access-token",
        http_get=fake_get,
    )
    assert provider.get_secret("ANTHROPIC_API_KEY") == "sk-ant-test"
    # Second call served from cache
    assert provider.get_secret("anthropic-api-key") == "sk-ant-test"
    assert provider.get_secret("MISSING_KEY") is None
    assert len(calls) == 2
    assert calls[0][1]["Authorization"] == "Bearer oidc-access-token"
