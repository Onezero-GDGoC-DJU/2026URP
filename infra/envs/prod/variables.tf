variable "alert_email" {
  description = "예산/알람 수신 이메일 (팀 공용 주소)"
  type        = string
}

variable "monthly_budget_usd" {
  type    = number
  default = 5
}

variable "raw_bucket_name" {
  description = "S3 raw 버킷명 (전역 고유)"
  type        = string
  default     = "student-github-dashboard-raw-events"
}

variable "web_bucket_name" {
  description = "S3 web 버킷명 (전역 고유)"
  type        = string
  default     = "student-github-dashboard-web"
}

variable "instance_type" {
  description = "EC2 유형. Free Tier eligible인지 콘솔에서 확인 (명세 12장)"
  type        = string
  default     = "t3.small"
}

variable "admin_ssh_cidrs" {
  description = "SSH 허용 IP. 기본은 닫힘 → SSM Session Manager 사용"
  type        = list(string)
  default     = []
}

variable "collect_enabled" {
  description = "false면 EC2, 퍼블릭 IP, RDS를 만들지 않는다 (수집을 쉬는 동안 비용 0). 'sgd aws close' / 'sgd aws open'이 바꾼다"
  type        = bool
  default     = true
}

variable "rds_deletion_protection" {
  description = "종료(destroy) 때만 false (13-5)"
  type        = bool
  default     = true
}

variable "db_password" {
  description = "RDS 비밀번호. 'sgd'가 SSM db-password 값을 TF_VAR_db_password로 넘긴다. state에 저장되지 않는다"
  type        = string
  sensitive   = true
  ephemeral   = true
  default     = null
}

variable "app_version" {
  description = "api/worker 이미지 태그 = /api/version 값 (T4: v0.1.0 → v0.2.0)"
  type        = string
  default     = "v0.1.0"
}

variable "image_prefix" {
  description = "GHCR 이미지 이름 앞부분 (-api, -worker가 붙는다). 소문자"
  type        = string
  default     = "ghcr.io/onezero-gdgoc-dju/student-github-dashboard"
}

variable "github_app_id" {
  description = "GitHub App ID (숫자, 비밀 아님). App 생성 후 입력"
  type        = string
  default     = ""
}

variable "github_client_id" {
  description = "GitHub App Client ID (비밀 아님). App 생성 후 입력"
  type        = string
  default     = ""
}
