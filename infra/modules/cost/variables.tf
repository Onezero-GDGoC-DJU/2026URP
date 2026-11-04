variable "name_prefix" {
  type    = string
  default = "student-github-dashboard"
}

variable "alert_emails" {
  description = "예산 알림 수신 이메일 (팀 공용 주소)"
  type        = list(string)
}

variable "monthly_budget_usd" {
  description = "월 예산 상한 (USD). 0원 목표지만 이상 징후 조기 탐지용"
  type        = number
  default     = 5
}
