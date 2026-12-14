# ZAUM — GCP Production Deployment (Terraform)

Provisions a hardened Google Cloud environment ready to run ZAUM (`deploy/vps/compose.prod.yaml` + `host/` isolated per-person stacks):

- **VPC + Static IP + Firewall:** Exposes only ports `80`/`443` (for Caddy automatic Let's Encrypt HTTPS + `/ws/voice` WebSockets) and restricts SSH to Google IAP (`35.235.240.0/20`) by default.
- **Ubuntu 24.04 Compute Engine Host:** Pre-installs Docker, Compose v2, `restic`, `ufw`, and `fail2ban` (`e2-small` or `e2-medium` for lowest cost; scale up for multi-person hosting).
- **Hardened GCS Backup Bucket:** Enforced public-access prevention, versioning, 7-day soft delete, 30-day `nightly/` lifecycle, and a least-privilege `pg-backup` service account (`objectCreator` for append-only dumps + CEL prefix-scoped `objectAdmin` only on `pgbackrest/`).
- **Per-Being Private Archive Isolation (`beings.tf`):** One private GCS archive bucket with per-being service accounts restricted via IAM CEL conditions to read/write **only** under `objects/<being>/` (never bucket-wide listing), plus Secret Manager slots (`<being>-inside-ed25519`) populated out-of-band so private keys never touch Terraform state.
- **Optional Managed Cloud SQL PostgreSQL 17:** Set `-var="enable_cloud_sql=true"` to provision private Cloud SQL Postgres 17 with PITR; leave `false` (default) to run `pgvector/pgvector:pg17` right on the host VM for lowest cost.

## Quickstart

```bash
cd deploy/gcp
terraform init
terraform apply -var="project_id=YOUR_GCP_PROJECT_ID"
```

1. Point your domain's `A` record (e.g. `app.example.com`) to the `host_public_ip` output.
2. SSH via IAP (`gcloud compute ssh zaum-host --tunnel-through-iap --project=YOUR_GCP_PROJECT_ID`) and follow [`deploy/vps/README.md`](../vps/README.md) Steps 3–6 to launch with automatic HTTPS.
