"""Tests for cloud-agnostic deployment adapters (On-Prem, AWS, GCP)."""
from __future__ import annotations

import pytest

from host.cloud_adapters import (
    CloudAdapterError,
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
