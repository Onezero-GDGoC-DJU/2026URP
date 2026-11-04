variable "name_prefix" {
  type    = string
  default = "student-github-dashboard"
}

variable "region" {
  type    = string
  default = "ap-northeast-2"
}

variable "instance_type" {
  description = "Free Tier eligible 확인 후 사용 (명세 12장: 대상이 아니면 t3.micro 검토)"
  type        = string
  default     = "t3.small"
}

variable "subnet_id" {
  type = string
}

variable "security_group_id" {
  type = string
}

variable "raw_bucket_name" {
  description = "S3 raw 버킷 (배포 번들 deploy/ 포함)"
  type        = string
}

variable "web_bucket_name" {
  type = string
}

variable "queue_arn" {
  type = string
}

variable "dlq_arn" {
  type = string
}

variable "secret_param_arns" {
  description = "EC2가 읽는 SSM 파라미터 ARN (github-app-key, github-client-secret, session-secret, db-password, origin-verify, admin-token)"
  type        = list(string)
}

variable "webhook_secret_param_arn" {
  description = "명시적으로 거부할 파라미터 (Lambda 전용)"
  type        = string
}

variable "compose_version" {
  description = "Docker Compose 플러그인 버전 (github.com/docker/compose/releases)"
  type        = string
  default     = "v2.29.7"
}
