# 명세 4장/13-3: SSM SecureString 껍데기만 만든다. admin-token은 명세 8장 M1 임시 관리자 토큰용 (결정 0002).
# 실제 값은 `aws ssm put-parameter --overwrite`로 입력.
# 표준 티어 + 기본 키(aws/ssm) → 무료. Secrets Manager/고객관리형 KMS 금지(2-2).

locals {
  params = {
    "webhook-secret"       = "GitHub webhook HMAC secret (Lambda)"
    "github-app-key"       = "GitHub App private key PEM (worker only)"
    "github-client-secret" = "GitHub App OAuth client secret (API)"
    "session-secret"       = "Session signing secret (API)"
    "db-password"          = "RDS master password (API, worker)"
    "origin-verify"        = "CloudFront X-Origin-Verify header value (EC2/Caddy)"
    "admin-token"          = "Temporary admin token for GET /api/installations (API, M1)"
  }
}

resource "aws_ssm_parameter" "this" {
  for_each = local.params

  name        = "/${var.name_prefix}/${each.key}"
  description = each.value
  type        = "SecureString"
  tier        = "Standard"
  value       = "CHANGE_ME"

  lifecycle {
    ignore_changes = [value]
  }
}
