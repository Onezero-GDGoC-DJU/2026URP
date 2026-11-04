# RDS PostgreSQL (명세 4장, 2-3): db.t4g.micro, gp3 20GB, 단일 AZ, 자동 백업 7일, 삭제 보호 ON, 퍼블릭 접근 OFF.
#
# 비밀번호는 state에 남지 않게 write-only 속성(password_wo)으로 넘긴다 (명세 13-3).
# 값은 SSM /student-github-dashboard/db-password에 있고, sgd가 TF_VAR_db_password로 주입한다.
# 비밀번호를 바꾸려면 SSM 값을 바꾼 뒤 password_version을 1 올려서 apply.

resource "aws_db_subnet_group" "this" {
  name       = var.name_prefix
  subnet_ids = var.subnet_ids
}

resource "aws_db_instance" "this" {
  identifier     = var.name_prefix
  engine         = "postgres"
  engine_version = var.engine_version
  instance_class = "db.t4g.micro"

  allocated_storage     = 20
  max_allocated_storage = 0 # 자동 확장 끔 (20GB 고정)
  storage_type          = "gp3"
  storage_encrypted     = true # AWS 관리형 키(aws/rds), 추가 비용 없음

  db_name             = var.db_name
  username            = var.db_username
  password_wo         = var.db_password
  password_wo_version = var.password_version

  db_subnet_group_name   = aws_db_subnet_group.this.name
  vpc_security_group_ids = [var.security_group_id]
  availability_zone      = var.availability_zone
  multi_az               = false
  publicly_accessible    = false

  backup_retention_period = 7
  backup_window           = "18:00-18:30" # KST 03:00
  maintenance_window      = "sun:19:00-sun:19:30"
  copy_tags_to_snapshot   = true

  # 종료 시에는 pg_dump를 따로 보관하므로(2-5) 최종 스냅샷을 남기지 않는다 (스냅샷 보관 과금 방지)
  skip_final_snapshot = true
  deletion_protection = var.deletion_protection

  performance_insights_enabled = false
  monitoring_interval          = 0
  auto_minor_version_upgrade   = true
  apply_immediately            = false

  lifecycle {
    precondition {
      condition     = var.db_password != null && var.db_password != "CHANGE_ME" && length(coalesce(var.db_password, "")) >= 16
      error_message = "db_password가 없습니다. 'sgd up'(대상 aws)이 SSM db-password를 만든 뒤 TF_VAR_db_password로 넘깁니다."
    }
  }
}
