variable "name_prefix" {
  type    = string
  default = "student-github-dashboard"
}

variable "region" {
  type    = string
  default = "ap-northeast-2"
}

variable "admin_ssh_cidrs" {
  description = "SSH 22를 허용할 관리자 IP (예: [\"1.2.3.4/32\"]). 비우면 SSH 닫힘 → SSM Session Manager 사용"
  type        = list(string)
  default     = []
}
