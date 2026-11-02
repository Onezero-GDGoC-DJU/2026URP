# VPC, 서브넷, IGW, 라우팅, 보안그룹 (명세 4장). NAT 없음: EC2는 퍼블릭 서브넷에서 IGW로 나간다.
#
#   퍼블릭  10.0.1.0/24  (AZ a)  EC2
#   프라이빗 10.0.11.0/24 (AZ a)  RDS
#   프라이빗 10.0.12.0/24 (AZ c)  DB 서브넷 그룹 요건(2개 AZ)용, 인스턴스 없음

locals {
  az_a = "${var.region}a"
  az_c = "${var.region}c"
}

resource "aws_vpc" "this" {
  cidr_block           = "10.0.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true # EIP의 퍼블릭 DNS 이름(CloudFront 오리진)에 필요

  tags = { Name = var.name_prefix }
}

resource "aws_internet_gateway" "this" {
  vpc_id = aws_vpc.this.id
  tags   = { Name = var.name_prefix }
}

resource "aws_subnet" "public_a" {
  vpc_id            = aws_vpc.this.id
  cidr_block        = "10.0.1.0/24"
  availability_zone = local.az_a
  # 자동 퍼블릭 IP를 주지 않는다. EC2는 EIP 1개만 쓴다 (퍼블릭 IPv4 과금 최소화)
  map_public_ip_on_launch = false

  tags = { Name = "${var.name_prefix}-public-a" }
}

resource "aws_subnet" "private_a" {
  vpc_id            = aws_vpc.this.id
  cidr_block        = "10.0.11.0/24"
  availability_zone = local.az_a
  tags              = { Name = "${var.name_prefix}-private-a" }
}

resource "aws_subnet" "private_c" {
  vpc_id            = aws_vpc.this.id
  cidr_block        = "10.0.12.0/24"
  availability_zone = local.az_c
  tags              = { Name = "${var.name_prefix}-private-c" }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.this.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.this.id
  }
  tags = { Name = "${var.name_prefix}-public" }
}

resource "aws_route_table_association" "public_a" {
  subnet_id      = aws_subnet.public_a.id
  route_table_id = aws_route_table.public.id
}
# 프라이빗 서브넷은 VPC 기본 라우팅 테이블(로컬 경로만)을 쓴다 → 인터넷 경로 없음

# ---------------------------------------------------------------- 보안그룹

# CloudFront가 오리진에 접속할 때 쓰는 IP 대역 (AWS 관리형)
data "aws_ec2_managed_prefix_list" "cloudfront" {
  name = "com.amazonaws.global.cloudfront.origin-facing"
}

resource "aws_security_group" "app" {
  name        = "${var.name_prefix}-app"
  description = "EC2: HTTP 80 from CloudFront only. 8080 not exposed."
  vpc_id      = aws_vpc.this.id
  tags        = { Name = "${var.name_prefix}-app" }
}

resource "aws_vpc_security_group_ingress_rule" "app_http_from_cloudfront" {
  security_group_id = aws_security_group.app.id
  description       = "HTTP from CloudFront origin-facing"
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
  prefix_list_id    = data.aws_ec2_managed_prefix_list.cloudfront.id
}

# SSH는 기본으로 열지 않는다. 접속은 SSM Session Manager(무료)를 쓴다 (명세 9장).
resource "aws_vpc_security_group_ingress_rule" "app_ssh_admin" {
  for_each = toset(var.admin_ssh_cidrs)

  security_group_id = aws_security_group.app.id
  description       = "SSH from admin IP"
  ip_protocol       = "tcp"
  from_port         = 22
  to_port           = 22
  cidr_ipv4         = each.value
}

resource "aws_vpc_security_group_egress_rule" "app_all" {
  security_group_id = aws_security_group.app.id
  description       = "Outbound (GHCR, SQS, S3, SSM, GitHub API, RDS)"
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_security_group" "db" {
  name        = "${var.name_prefix}-db"
  description = "RDS: 5432 from EC2 security group only"
  vpc_id      = aws_vpc.this.id
  tags        = { Name = "${var.name_prefix}-db" }
}

resource "aws_vpc_security_group_ingress_rule" "db_from_app" {
  security_group_id            = aws_security_group.db.id
  description                  = "PostgreSQL from EC2"
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
  referenced_security_group_id = aws_security_group.app.id
}
