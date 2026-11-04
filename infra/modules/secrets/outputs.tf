output "names" {
  description = "짧은 이름 → 파라미터 이름 (예: webhook-secret → /student-github-dashboard/webhook-secret)"
  value       = { for k, p in aws_ssm_parameter.this : k => p.name }
}

output "arns" {
  description = "짧은 이름 → 파라미터 ARN (IAM 정책용)"
  value       = { for k, p in aws_ssm_parameter.this : k => p.arn }
}
