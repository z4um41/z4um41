# Keyless Amazon Bedrock IAM role federated via OIDC Web Identity (zero static AWS keys).
#
# When var.bedrock_google_sa_unique_id is provided, creates an IAM role trusting
# Google identity tokens for that single service account so a ZAUM deployment on
# GCP (or anywhere holding that service account identity) can invoke Amazon Bedrock
# models and discover available foundation models / inference profiles without storing
# any long-lived AWS access keys.

resource "aws_iam_role" "zaum_bedrock" {
  count                = var.bedrock_google_sa_unique_id != "" ? 1 : 0
  name                 = "${var.name_prefix}-bedrock"
  description          = "Keyless Amazon Bedrock model calls for ZAUM via OIDC Web Identity."
  max_session_duration = 3600

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = "accounts.google.com" }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = {
          "accounts.google.com:aud"  = var.bedrock_google_sa_unique_id
          "accounts.google.com:sub"  = var.bedrock_google_sa_unique_id
          "accounts.google.com:oaud" = "sts.amazonaws.com"
        }
      }
    }]
  })

  tags = {
    ManagedBy = "Terraform"
    Project   = var.name_prefix
  }
}

resource "aws_iam_role_policy" "zaum_bedrock_invoke" {
  count = var.bedrock_google_sa_unique_id != "" ? 1 : 0
  name  = "invoke-and-discover-models"
  role  = aws_iam_role.zaum_bedrock[0].id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "bedrock:InvokeModel",
          "bedrock:InvokeModelWithResponseStream",
          "bedrock:Converse",
          "bedrock:ConverseStream",
        ]
        Resource = [
          "arn:aws:bedrock:*::foundation-model/*",
          "arn:aws:bedrock:*:${data.aws_caller_identity.current.account_id}:inference-profile/*",
        ]
      },
      {
        Effect = "Allow"
        Action = [
          "bedrock:ListFoundationModels",
          "bedrock:GetFoundationModel",
          "bedrock:ListInferenceProfiles",
          "bedrock:GetInferenceProfile",
        ]
        Resource = "*"
      },
    ]
  })
}
