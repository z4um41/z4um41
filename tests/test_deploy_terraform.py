"""Checks for portable GCP and AWS Terraform deployment skeletons."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_gcp_and_aws_terraform_skeletons_exist_and_are_clean():
    for cloud in ("gcp", "aws"):
        cdir = ROOT / "deploy" / cloud
        for fname in ("main.tf", "variables.tf", "outputs.tf", "README.md"):
            fp = cdir / fname
            assert fp.is_file(), f"Missing {fp}"
            text = fp.read_text(encoding="utf-8")
            for forbidden in ("poiesis", "praxis", "@john:zaum.ai", "100.100.0."):
                assert forbidden not in text

    gcp_main = (ROOT / "deploy/gcp/main.tf").read_text(encoding="utf-8")
    assert "google_sql_database_instance" in gcp_main and "POSTGRES_17" in gcp_main
    assert "google_storage_bucket" in gcp_main
    assert "google_secret_manager_secret" in gcp_main
    assert "google_compute_instance" in gcp_main

    aws_main = (ROOT / "deploy/aws/main.tf").read_text(encoding="utf-8")
    assert "aws_db_instance" in aws_main and 'engine_version         = "17"' in aws_main
    assert "aws_s3_bucket" in aws_main
    assert "aws_secretsmanager_secret" in aws_main
    assert "aws_instance" in aws_main
