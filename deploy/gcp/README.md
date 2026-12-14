# GCP Production Deployment (Terraform — Keyless Secret Manager & OIDC)

Provisions a hardened, brand-neutral Google Cloud environment for your own personal or business domain (`var.domain` + `var.name_prefix`) with **zero static keys**:

- **Keyless Secret Manager Single Source of Truth (`secrets.tf`):** Dedicated `${var.name_prefix}-runtime` service account attached to the VM with least-privilege `roles/secretmanager.secretAccessor` only on declared secrets. Secrets are fetched into RAM-only `tmpfs` (`/run/app-secrets/env`) at boot via [`boot-from-gcp.sh`](boot-from-gcp.sh) — zero `.env` secrets on persistent disk, zero service-account JSON key files.
- **OIDC Everywhere:**
  - **GitHub Actions → GCP:** Set `var.github_oidc_repository = "owner/repo"` to create a Workload Identity Pool & Provider restricted strictly to that repo.
  - **GCP → AWS Bedrock:** Pass the `runtime_service_account_unique_id` output into `deploy/aws` `var.bedrock_google_sa_unique_id` for keyless cross-cloud `sts:AssumeRoleWithWebIdentity`.
- **VPC + Static IP + Firewall:** Exposes only ports `80`/`443` (for Caddy automatic Let's Encrypt HTTPS + `/ws/voice` WebSockets) and restricts SSH to Google IAP (`35.235.240.0/20`) by default.
- **Hardened GCS Backups & Per-Being Archives (`beings.tf`):** Enforced public-access prevention, versioning, 7-day soft delete, 30-day `nightly/` lifecycle, and per-being service accounts restricted via IAM CEL conditions to read/write **only** under `objects/<being>/`.
- **Optional Managed Cloud SQL PostgreSQL 17:** Set `-var="enable_cloud_sql=true"` for managed Postgres 17 + PITR; leave `false` (default) to run `pgvector/pgvector:pg17` on the host VM for lowest cost.

## Quickstart

```bash
cd deploy/gcp
terraform init
terraform apply \
  -var="project_id=YOUR_GCP_PROJECT_ID" \
  -var="name_prefix=myorg" \
  -var="domain=assistant.example.com" \
  -var="tls_email=ops@example.com"
```

1. Point your domain's `A` record (`assistant.example.com`) to the `host_public_ip` output.
2. Add your provider API key versions into GCP Secret Manager (out-of-band, never in Terraform state):
   ```bash
   printf '%s' "$ANTHROPIC_API_KEY" | gcloud secrets versions add anthropic-api-key --data-file=- --project=YOUR_GCP_PROJECT_ID
   printf '%s' "$ELEVENLABS_API_KEY" | gcloud secrets versions add elevenlabs-api-key --data-file=- --project=YOUR_GCP_PROJECT_ID
   ```
3. SSH via IAP and boot directly from Secret Manager (RAM-only `tmpfs`):
   ```bash
   gcloud compute ssh myorg-host --tunnel-through-iap --project=YOUR_GCP_PROJECT_ID
   sudo bash /opt/app/deploy/gcp/boot-from-gcp.sh
   ```
