# ZAUM Open — AWS Deployment Skeleton

Provisions a private VPC across two availability zones, an encrypted private RDS PostgreSQL 17 instance, an AES-256 encrypted S3 backup bucket, Secrets Manager storage for the host admin token, and an EC2 host prepared for isolated per-person ZAUM Docker stacks (`host/`).

```bash
cd deploy/aws
terraform init
terraform plan -var="host_ami_id=ami-xxxxxxxxxxxxxxxxx"
```
