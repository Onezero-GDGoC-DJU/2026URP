# 적용 순서 (명세 13-4). 'sgd up'(대상 aws)이 순서와 비밀값 생성을 자동으로 처리한다.
#   1. cost, secrets       (11/2)
#   2. ingest              (11/3)
#   ── 여기서 sgd가 SSM 비밀값(db-password, origin-verify 등)을 생성 ──
#   3. network, data, app  (11/4)
#   4. web, deploy 번들    (11/12)
#
# 수집을 쉬는 동안(collect_enabled = false)에는 켜 둔 시간만큼 과금되는 data(RDS)와 app(EC2, 퍼블릭 IP)을 만들지 않는다.
# 수신(ingest), 화면(web), 네트워크(VPC, 보안그룹: 무료), 비밀값은 그대로 둔다. 'sgd aws close' / 'sgd aws open'.

module "cost" {
  source             = "../../modules/cost"
  alert_emails       = [var.alert_email]
  monthly_budget_usd = var.monthly_budget_usd
}

module "secrets" {
  source = "../../modules/secrets"
}

module "ingest" {
  source = "../../modules/ingest"

  raw_bucket_name           = var.raw_bucket_name
  webhook_secret_param_name = module.secrets.names["webhook-secret"]
  webhook_secret_param_arn  = module.secrets.arns["webhook-secret"]
  alert_email               = var.alert_email
  lambda_source_dir         = "${path.root}/../../../lambda/ingest/src"
  lambda_zip_path           = "${path.root}/.build/ingest.zip"
}

module "network" {
  source          = "../../modules/network"
  admin_ssh_cidrs = var.admin_ssh_cidrs
}

module "data" {
  source = "../../modules/data"
  count  = var.collect_enabled ? 1 : 0

  subnet_ids          = module.network.private_subnet_ids
  security_group_id   = module.network.db_security_group_id
  db_password         = var.db_password
  deletion_protection = var.rds_deletion_protection
}

module "app" {
  source = "../../modules/app"
  count  = var.collect_enabled ? 1 : 0

  instance_type     = var.instance_type
  subnet_id         = module.network.public_subnet_id
  security_group_id = module.network.app_security_group_id
  raw_bucket_name   = module.ingest.raw_bucket_name
  web_bucket_name   = var.web_bucket_name
  queue_arn         = module.ingest.queue_arn
  dlq_arn           = module.ingest.dlq_arn
  secret_param_arns = [
    for k, arn in module.secrets.arns : arn if k != "webhook-secret"
  ]
  webhook_secret_param_arn = module.secrets.arns["webhook-secret"]
}

module "web" {
  source = "../../modules/web"

  web_bucket_name          = var.web_bucket_name
  app_origin_domain        = var.collect_enabled ? module.app[0].public_dns : ""
  origin_verify_param_name = module.secrets.names["origin-verify"]
}

# count를 붙이기 전에 만든 자원을 그대로 쓴다 (다시 만들지 않는다)
moved {
  from = module.data
  to   = module.data[0]
}

moved {
  from = module.app
  to   = module.app[0]
}
