# ZAUM Open — GCP Deployment Skeleton

Provisions a private VPC, Cloud SQL PostgreSQL 17 instance (with PITR enabled), encrypted GCS backup bucket, Secret Manager entry for the host admin token, and a Debian 12 Compute Engine host prepared for isolated per-person ZAUM Docker stacks (`host/`).

```bash
cd deploy/gcp
terraform init
terraform plan -var="project_id=YOUR_GCP_PROJECT_ID"
```
