# ZAUM — AWS Production Deployment (Terraform)

Provisions a hardened AWS environment ready to run ZAUM (`deploy/vps/compose.prod.yaml` + `host/` isolated per-person stacks):

- **VPC + Security Group:** Exposes only ports `80`/`443` (for Caddy automatic Let's Encrypt HTTPS + `/ws/voice` WebSockets); direct SSH is disabled by default (use AWS SSM Session Manager, or set `ssh_source_cidr`).
- **EC2 Host (`t4g.medium` default):** Pre-installs Docker, Compose v2, `restic`, `ufw`, and `fail2ban` on an encrypted EBS volume.
- **Hardened S3 Backup Bucket:** All public access blocked, versioning enabled, AES-256 encryption, and 30-day `nightly/` lifecycle expiration.
- **Optional Managed RDS PostgreSQL 17:** Set `-var="enable_rds=true"` to provision private encrypted RDS Postgres 17; leave `false` (default) to run `pgvector/pgvector:pg17` right on the EC2 host for lowest cost.
- **Optional Keyless Amazon Bedrock Federation (`bedrock.tf`):** Pass `-var="bedrock_google_sa_unique_id=<SA_UNIQUE_ID>"` to create an OIDC-federated IAM role (`sts:AssumeRoleWithWebIdentity`) for invoking Bedrock foundation models and inference profiles with zero static AWS keys.

## Quickstart

```bash
cd deploy/aws
terraform init
terraform plan -var="host_ami_id=ami-xxxxxxxxxxxxxxxxx"
```
