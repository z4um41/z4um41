# Keyless Secret Manager single-source-of-truth + GitHub Actions OIDC Workload Identity.
#
# - Zero static service account JSON keys anywhere.
# - The host VM runs as the dedicated runtime service account and fetches only the
#   declared secrets from Secret Manager via GCE Metadata Server (ADC).
# - When var.github_oidc_repository is set, CI/CD authenticates via GitHub OIDC
#   Workload Identity Federation restricted strictly to that repository.

resource "google_service_account" "runtime" {
  account_id   = "${var.name_prefix}-runtime"
  display_name = "Keyless runtime identity for ${var.name_prefix} host (Secret Manager + backups)"
}

resource "google_secret_manager_secret" "app_secrets" {
  for_each  = toset(var.secret_names)
  secret_id = "${var.secret_prefix}${each.key}"
  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_iam_member" "runtime_secret_access" {
  for_each  = google_secret_manager_secret.app_secrets
  secret_id = each.value.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_secret_manager_secret_iam_member" "runtime_host_admin_access" {
  secret_id = google_secret_manager_secret.host_admin_token.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.runtime.email}"
}

# Optional GitHub Actions OIDC Workload Identity Federation (zero static deploy keys).
resource "google_iam_workload_identity_pool" "github" {
  count                     = var.github_oidc_repository != "" ? 1 : 0
  workload_identity_pool_id = "${var.name_prefix}-github-oidc"
  display_name              = "${var.name_prefix} GitHub Actions OIDC"
  description               = "Keyless OIDC federation for GitHub Actions deployments"
}

resource "google_iam_workload_identity_pool_provider" "github" {
  count                              = var.github_oidc_repository != "" ? 1 : 0
  workload_identity_pool_id          = google_iam_workload_identity_pool.github[0].workload_identity_pool_id
  workload_identity_pool_provider_id = "github-actions"
  display_name                       = "GitHub Actions OIDC Provider"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }

  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
    "attribute.ref"        = "assertion.ref"
  }

  attribute_condition = "assertion.repository == '${var.github_oidc_repository}'"
}

resource "google_service_account" "ci_deploy" {
  count        = var.github_oidc_repository != "" ? 1 : 0
  account_id   = "${var.name_prefix}-ci-deploy"
  display_name = "Keyless GitHub OIDC deploy identity for ${var.github_oidc_repository}"
}

resource "google_service_account_iam_member" "github_oidc_binding" {
  count              = var.github_oidc_repository != "" ? 1 : 0
  service_account_id = google_service_account.ci_deploy[0].name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github[0].name}/attribute.repository/${var.github_oidc_repository}"
}
