variable "name_prefix" {
  type    = string
  default = "student-github-dashboard"
}

variable "subnet_ids" {
  description = "프라이빗 서브넷 2개 (AZ a, c)"
  type        = list(string)
}

variable "security_group_id" {
  type = string
}

variable "availability_zone" {
  description = "EC2와 같은 AZ (지연, AZ 간 전송 비용 최소화)"
  type        = string
  default     = "ap-northeast-2a"
}

variable "engine_version" {
  type    = string
  default = "17"
}

variable "db_name" {
  type    = string
  default = "dashboard"
}

variable "db_username" {
  type    = string
  default = "dashboard"
}

variable "db_password" {
  description = "SSM db-password 값. state에 저장되지 않는다 (ephemeral + write-only)"
  type        = string
  sensitive   = true
  ephemeral   = true
  default     = null
}

variable "password_version" {
  description = "비밀번호를 바꿀 때만 1 올린다"
  type        = number
  default     = 1
}

variable "deletion_protection" {
  description = "종료(destroy) 때만 false (13-5)"
  type        = bool
  default     = true
}
