#!/usr/bin/env bash
# Keyless GCP boot launcher: fetches secrets from GCP Secret Manager into RAM-only
# tmpfs (/run/app-secrets/env) using the VM's attached OIDC/metadata identity and
# launches the production Docker Compose stack. Zero static keys, zero persistent .env.
set -euo pipefail

REPO_DIR="${APP_REPO_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
META_URL="http://metadata.google.internal/computeMetadata/v1"

meta_get() {
  curl -fsS -H "Metadata-Flavor: Google" "${META_URL}/$1" 2>/dev/null || true
}

PROJECT_ID="${GCP_PROJECT_ID:-$(meta_get project/project-id)}"
DOMAIN="${APP_DOMAIN:-$(meta_get instance/attributes/app-domain)}"
TLS_EMAIL="${TLS_EMAIL:-$(meta_get instance/attributes/tls-email)}"
SECRET_PREFIX="${SECRET_PREFIX:-$(meta_get instance/attributes/secret-prefix)}"

if [[ -z "${PROJECT_ID}" ]]; then
  echo "ERROR: Set GCP_PROJECT_ID (or run on a GCE VM with metadata server access)." >&2
  exit 1
fi
if [[ -z "${DOMAIN}" || -z "${TLS_EMAIL}" ]]; then
  echo "ERROR: Set APP_DOMAIN and TLS_EMAIL (or Terraform var.domain / var.tls_email)." >&2
  exit 1
fi

# /run is RAM-backed tmpfs on Ubuntu/Debian; secrets never touch persistent disk.
SECRETS_DIR="/run/app-secrets"
ENV_FILE="${SECRETS_DIR}/env"
mkdir -p "${SECRETS_DIR}"
chmod 700 "${SECRETS_DIR}"
umask 077

cat > "${ENV_FILE}" <<EOF
ZAUM_DOMAIN=${DOMAIN}
ZAUM_EMAIL=${TLS_EMAIL}
ZAUM_DEPLOYMENT_TARGET=gcp
ZAUM_VOICE_PIPELINE=${VOICE_PIPELINE:-elevenlabs}
ZAUM_FACE_BRAIN=${FACE_BRAIN:-auto}
EOF

# Map GCP Secret Manager IDs -> container env vars (all optional; missing secrets skipped cleanly).
declare -A SECRET_MAP=(
  ["anthropic-api-key"]="ANTHROPIC_API_KEY"
  ["openai-api-key"]="OPENAI_API_KEY"
  ["gemini-api-key"]="GEMINI_API_KEY"
  ["openrouter-api-key"]="OPENROUTER_API_KEY"
  ["huggingface-api-key"]="HUGGINGFACE_API_KEY"
  ["elevenlabs-api-key"]="ELEVENLABS_API_KEY"
  ["elevenlabs-voice-id"]="ELEVENLABS_VOICE_ID"
  ["google-oauth-client-id"]="GOOGLE_OAUTH_CLIENT_ID"
  ["google-oauth-client-secret"]="GOOGLE_OAUTH_CLIENT_SECRET"
  ["owner-sso-emails"]="ZAUM_OWNER_SSO_EMAILS"
  ["github-oauth-client-id"]="GITHUB_OAUTH_CLIENT_ID"
  ["github-oauth-client-secret"]="GITHUB_OAUTH_CLIENT_SECRET"
  ["slack-oauth-client-id"]="SLACK_OAUTH_CLIENT_ID"
  ["slack-oauth-client-secret"]="SLACK_OAUTH_CLIENT_SECRET"
  ["github-app-id"]="GITHUB_APP_ID"
  ["github-app-installation-id"]="GITHUB_APP_INSTALLATION_ID"
  ["github-app-private-key"]="GITHUB_APP_PRIVATE_KEY"
  ["github-issues-token"]="GITHUB_ISSUES_TOKEN"
  ["app-github-repo"]="APP_GITHUB_REPO"
  ["twilio-account-sid"]="TWILIO_ACCOUNT_SID"
  ["twilio-auth-token"]="TWILIO_AUTH_TOKEN"
  ["twilio-phone-number"]="TWILIO_PHONE_NUMBER"
)

for secret_slug in "${!SECRET_MAP[@]}"; do
  env_key="${SECRET_MAP[$secret_slug]}"
  secret_id="${SECRET_PREFIX}${secret_slug}"
  if val="$(gcloud secrets versions access latest --secret="${secret_id}" --project="${PROJECT_ID}" 2>/dev/null)"; then
    if [[ -n "${val}" ]]; then
      # Escape literal newlines (e.g. PEM private keys) so Docker Compose --env-file stays single-line.
      val="${val//$'\n'/\\n}"
      printf '%s=%s\n' "${env_key}" "${val}" >> "${ENV_FILE}"
      echo "Loaded secret ${secret_id} -> ${env_key}"
    fi
  fi
done

echo "==> Starting production stack for https://${DOMAIN} using RAM-only Secret Manager env..."
exec docker compose \
  --env-file "${ENV_FILE}" \
  -f "${REPO_DIR}/compose.yaml" \
  -f "${REPO_DIR}/deploy/vps/compose.prod.yaml" \
  up -d --build
