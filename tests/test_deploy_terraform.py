"""Checks for portable GCP and AWS Terraform deployment skeletons."""
import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_gcp_and_aws_terraform_skeletons_exist_and_are_clean():
    for cloud in ("gcp", "aws"):
        cdir = ROOT / "deploy" / cloud
        for fname in ("main.tf", "variables.tf", "outputs.tf", "README.md"):
            fp = cdir / fname
            assert fp.is_file(), f"Missing {fp}"
            text = fp.read_text(encoding="utf-8")
            for forbidden in ("100.100.0.",):
                assert forbidden not in text
            # Private host and personal names are kept out of this public file as SHA-256 digests of the lowercase word.
            words = {hashlib.sha256(w.encode()).hexdigest() for w in re.findall(r"[a-z0-9]+", text.lower())}
            assert not words & {"96d9632f363564cc3032521409cf22a852f2032eec099ed5967c0d000cec607a",
                                "cda29d1b2328aa9b46eeadf232cd1110ae65a8b1234d6915d71e925f039f31ea",
                                "d5007cc3f96992ad0c10be2fda2a18bc06d8fa1a5a1672e2f131682f47e28039"}

    gcp_main = (ROOT / "deploy/gcp/main.tf").read_text(encoding="utf-8")
    assert "google_sql_database_instance" in gcp_main and "POSTGRES_17" in gcp_main
    assert "google_storage_bucket" in gcp_main
    assert 'public_access_prevention    = "enforced"' in gcp_main
    assert "pgbackrest-prefix-only" in gcp_main
    assert "google_secret_manager_secret" in gcp_main
    assert "google_compute_instance" in gcp_main

    gcp_beings = (ROOT / "deploy/gcp/beings.tf").read_text(encoding="utf-8")
    assert "google_storage_bucket" in gcp_beings and "agent_archives" in gcp_beings
    assert "startsWith" in gcp_beings
    assert "being_inside_ed25519" in gcp_beings

    gcp_secrets = (ROOT / "deploy/gcp/secrets.tf").read_text(encoding="utf-8")
    assert "google_iam_workload_identity_pool" in gcp_secrets
    assert "token.actions.githubusercontent.com" in gcp_secrets
    assert "roles/secretmanager.secretAccessor" in gcp_secrets

    gcp_runner = (ROOT / "deploy/gcp/boot-from-gcp.sh").read_text(encoding="utf-8")
    assert "/run/app-secrets" in gcp_runner
    assert "gcloud secrets versions access latest" in gcp_runner

    aws_main = (ROOT / "deploy/aws/main.tf").read_text(encoding="utf-8")
    assert "aws_db_instance" in aws_main and 'engine_version          = "17"' in aws_main
    assert "aws_s3_bucket" in aws_main
    assert "aws_s3_bucket_public_access_block" in aws_main
    assert "aws_secretsmanager_secret" in aws_main
    assert "aws_instance" in aws_main

    aws_bedrock = (ROOT / "deploy/aws/bedrock.tf").read_text(encoding="utf-8")
    assert "sts:AssumeRoleWithWebIdentity" in aws_bedrock
    assert "bedrock:InvokeModel" in aws_bedrock
    assert "bedrock:ListFoundationModels" in aws_bedrock


def test_single_host_vps_deploy_kit_exists_and_is_clean():
    vdir = ROOT / "deploy" / "vps"
    expected_files = (
        "Caddyfile",
        "compose.prod.yaml",
        "env.prod.example",
        "harden-ubuntu.sh",
        "backup.sh",
        "README.md",
    )
    forbidden_hashes = {
        "96d9632f363564cc3032521409cf22a852f2032eec099ed5967c0d000cec607a",
        "cda29d1b2328aa9b46eeadf232cd1110ae65a8b1234d6915d71e925f039f31ea",
        "d5007cc3f96992ad0c10be2fda2a18bc06d8fa1a5a1672e2f131682f47e28039",
    }
    for fname in expected_files:
        fp = vdir / fname
        assert fp.is_file(), f"Missing {fp}"
        text = fp.read_text(encoding="utf-8")
        assert "100.100.0." not in text
        words = {hashlib.sha256(w.encode()).hexdigest() for w in re.findall(r"[a-z0-9]+", text.lower())}
        assert not words & forbidden_hashes

    caddyfile = (vdir / "Caddyfile").read_text(encoding="utf-8")
    for route in ("/ws/voice", "/v1/face/*", "/twilio/*", "/_matrix/*"):
        assert route in caddyfile
    assert "reverse_proxy face-outside:8090" in caddyfile
    assert "reverse_proxy zaum-api:8000" in caddyfile
    assert "reverse_proxy synapse:8008" in caddyfile

    prod_compose = (vdir / "compose.prod.yaml").read_text(encoding="utf-8")
    assert "caddy:2-alpine" in prod_compose
    assert "127.0.0.1:8000:8000" in prod_compose
    assert "127.0.0.1:8008:8008" in prod_compose
    assert "127.0.0.1:8090:8090" in prod_compose
