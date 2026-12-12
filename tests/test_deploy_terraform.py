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
    assert "google_secret_manager_secret" in gcp_main
    assert "google_compute_instance" in gcp_main

    aws_main = (ROOT / "deploy/aws/main.tf").read_text(encoding="utf-8")
    assert "aws_db_instance" in aws_main and 'engine_version         = "17"' in aws_main
    assert "aws_s3_bucket" in aws_main
    assert "aws_secretsmanager_secret" in aws_main
    assert "aws_instance" in aws_main
