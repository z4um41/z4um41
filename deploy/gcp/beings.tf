# Per-being private archive isolation and out-of-band Ed25519 key secrets.
#
# One private archive bucket holds a prefix per being (<being>/). Each being's
# dedicated service account can create and read objects ONLY under its own prefix
# and can never list the bucket. Key material is written to Secret Manager out-of-band
# so private keys never land in Terraform state.

resource "google_storage_bucket" "agent_archives" {
  name                        = "${var.project_id}-${var.name_prefix}-archives"
  location                    = var.region
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false

  soft_delete_policy {
    retention_duration_seconds = 604800
  }
}

resource "google_service_account" "being_archive" {
  for_each     = toset(var.beings)
  account_id   = "${var.name_prefix}-${each.key}-arch"
  display_name = "${each.key} private archive (${each.key}/ prefix only)"
}

resource "google_storage_bucket_iam_member" "being_archive_write" {
  for_each = toset(var.beings)
  bucket   = google_storage_bucket.agent_archives.name
  role     = "roles/storage.objectCreator"
  member   = "serviceAccount:${google_service_account.being_archive[each.key].email}"
  condition {
    title      = "${each.key}-prefix-write"
    expression = "resource.name.startsWith(\"projects/_/buckets/${google_storage_bucket.agent_archives.name}/objects/${each.key}/\")"
  }
}

resource "google_storage_bucket_iam_member" "being_archive_read" {
  for_each = toset(var.beings)
  bucket   = google_storage_bucket.agent_archives.name
  role     = "roles/storage.objectViewer"
  member   = "serviceAccount:${google_service_account.being_archive[each.key].email}"
  condition {
    title      = "${each.key}-prefix-read"
    expression = "resource.name.startsWith(\"projects/_/buckets/${google_storage_bucket.agent_archives.name}/objects/${each.key}/\")"
  }
}

resource "google_secret_manager_secret" "being_inside_ed25519" {
  for_each  = toset(var.beings)
  secret_id = "${var.name_prefix}-${each.key}-inside-ed25519"
  labels    = { being = each.key, side = "inside" }
  replication {
    auto {}
  }
}
