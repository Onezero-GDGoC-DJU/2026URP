# state 버킷 이름은 계정마다 다르므로(student-github-dashboard-tfstate-<계정ID>) init 때 지정한다.
#   자동:  sgd up  (대상 aws) → 버킷 생성과 init까지 처리
#   수동:  terraform init -backend-config="bucket=student-github-dashboard-tfstate-<계정ID>"
terraform {
  backend "s3" {
    key          = "prod/terraform.tfstate"
    region       = "ap-northeast-2"
    encrypt      = true
    use_lockfile = true
  }
}
