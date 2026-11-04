variable "name_prefix" {
  type    = string
  default = "student-github-dashboard"
}

variable "raw_bucket_name" {
  description = "S3 raw 버킷명 (전역 고유. 충돌 시 접미사 추가)"
  type        = string
  default     = "student-github-dashboard-raw-events"
}

variable "raw_retention_days" {
  description = "raw 이벤트 보관 일수 (명세 12장 기본값 90)"
  type        = number
  default     = 90
}

variable "force_destroy" {
  description = "종료 시에만 true로 바꿔 destroy (13-5)"
  type        = bool
  default     = false
}

variable "webhook_secret_param_name" {
  type = string
}

variable "webhook_secret_param_arn" {
  type = string
}

variable "alert_email" {
  description = "알람 수신 이메일 (팀 공용 주소)"
  type        = string
}

variable "lambda_source_dir" {
  description = "수신 함수 소스 디렉터리 (lambda/ingest/src)"
  type        = string
}

variable "lambda_zip_path" {
  description = "archive_file 출력 경로"
  type        = string
}
