variable "name_prefix" {
  type    = string
  default = "student-github-dashboard"
}

variable "web_bucket_name" {
  type    = string
  default = "student-github-dashboard-web"
}

variable "app_origin_domain" {
  description = "EC2 EIP의 퍼블릭 DNS (ec2-x-x-x-x.ap-northeast-2.compute.amazonaws.com)"
  type        = string
}

variable "origin_verify_param_name" {
  type = string
}

variable "force_destroy" {
  description = "종료 시에만 true"
  type        = bool
  default     = false
}
