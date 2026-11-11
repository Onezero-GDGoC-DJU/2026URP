output "webhook_url" {
  description = "GitHub App 설정의 Webhook URL"
  value       = module.ingest.webhook_url
}

output "web_url" {
  description = "서비스 주소 (CloudFront). GitHub App의 Callback URL = <web_url>/auth/github/callback"
  value       = module.web.url
}

output "github_app_urls" {
  description = "GitHub App 설정에 넣을 주소들"
  value = {
    webhook_url  = module.ingest.webhook_url
    callback_url = "${module.web.url}/auth/github/callback"
    setup_url    = "${module.web.url}/install/complete"
    homepage_url = module.web.url
  }
}

output "queue_url" {
  value = module.ingest.queue_url
}

output "dlq_url" {
  value = module.ingest.dlq_url
}

output "raw_bucket_name" {
  value = module.ingest.raw_bucket_name
}

output "web_bucket_name" {
  value = module.web.web_bucket_name
}

output "cloudfront_distribution_id" {
  value = module.web.distribution_id
}

output "app_instance_id" {
  description = "Session Manager 접속: aws ssm start-session --target <이 값>"
  value       = one(module.app[*].instance_id)
}

output "app_public_ip" {
  value = one(module.app[*].public_ip)
}

output "rds_address" {
  value = one(module.data[*].address)
}

output "ssm_parameter_names" {
  value = module.secrets.names
}
