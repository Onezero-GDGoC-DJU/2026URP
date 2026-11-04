# EC2 1대 (명세 4장, 2-3): t3.small, 루트 20GB gp3, 퍼블릭 서브넷, EIP 1개, 상세 모니터링 끔.
# 컨테이너(caddy, api, worker)는 S3 deploy/ 번들과 SSM 비밀값으로 기동한다 (compose/deploy/, 결정 0002).
#
#   재생성 시험(T14):  terraform apply -replace=module.app.aws_instance.app
#   버전 교체(T4):     tfvars의 app_version 변경 → apply → 'sgd aws deploy'

data "aws_ssm_parameter" "al2023" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

resource "aws_instance" "app" {
  ami                         = data.aws_ssm_parameter.al2023.insecure_value
  instance_type               = var.instance_type
  subnet_id                   = var.subnet_id
  vpc_security_group_ids      = [var.security_group_id]
  iam_instance_profile        = aws_iam_instance_profile.app.name
  associate_public_ip_address = false # 퍼블릭 IP는 EIP 1개만
  monitoring                  = false # 상세 모니터링 과금 방지 (2-2)

  # t3 기본값 unlimited는 CPU 크레딧 초과분이 과금된다
  credit_specification {
    cpu_credits = "standard"
  }

  # IMDSv2만 허용. hop limit 2 = 컨테이너(worker)가 역할 자격증명을 받을 수 있음. api는 iptables로 차단 (deploy.sh)
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 2
  }

  root_block_device {
    volume_size           = 20
    volume_type           = "gp3"
    encrypted             = true
    delete_on_termination = true
  }

  user_data = templatefile("${path.module}/templates/user_data.sh.tftpl", {
    raw_bucket      = var.raw_bucket_name
    name_prefix     = var.name_prefix
    region          = var.region
    compose_version = var.compose_version
  })
  user_data_replace_on_change = true

  tags = { Name = "${var.name_prefix}-app" }

  lifecycle {
    # 새 AMI가 나올 때마다 교체되지 않게 한다 (T13). 최신 AMI로 바꾸려면 -replace
    # associate_public_ip_address: 만들 때만 쓰는 값(false, 퍼블릭 IP는 EIP 하나). EIP가 붙으면 AWS가 true로
    #   돌려줘서 plan마다 '교체'가 나왔다 (11/4 v0.3.1 배포 때 EC2가 교체됨). 이후 차이는 무시한다
    ignore_changes = [ami, associate_public_ip_address]
  }
}

resource "aws_eip" "app" {
  domain   = "vpc"
  instance = aws_instance.app.id
  tags     = { Name = "${var.name_prefix}-app" }
}
