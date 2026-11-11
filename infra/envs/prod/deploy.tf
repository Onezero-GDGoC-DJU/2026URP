# EC2 배포 번들 (명세 13-2): s3://<raw 버킷>/deploy/ 에 올리면 EC2의 sgd-deploy가 받아서 실행한다.
#   deploy.sh   번들 받기 → SSM 비밀값을 파일로 → api의 IMDS 차단 → compose up
#   compose.yml caddy + api + worker (compose/deploy/compose.yml)
#   Caddyfile   로컬과 같은 파일 (compose/caddy/Caddyfile)
#   app.env     비밀이 아닌 설정값 (아래). 비밀값은 여기 넣지 않는다.
#
# 번들이 바뀌어도 EC2는 교체되지 않는다. 반영: 'sgd aws deploy' (SSM Run Command로 sgd-deploy 재실행)
# raw 버킷 수명주기는 태그 kind=raw-event에만 걸려 있어 deploy/는 삭제되지 않는다.

locals {
  deploy_prefix = "deploy/"
  repo_root     = "${path.root}/../../.."

  app_env = {
    APP_VERSION  = var.app_version
    IMAGE_API    = "${var.image_prefix}-api"
    IMAGE_WORKER = "${var.image_prefix}-worker"
    AWS_REGION   = "ap-northeast-2"

    QUEUE_URL  = module.ingest.queue_url
    RAW_BUCKET = module.ingest.raw_bucket_name
    WEB_BUCKET = module.web.web_bucket_name

    # collect_enabled = false면 RDS가 없다. 그때는 app.env도 만들지 않는다 (아래 count)
    DB_HOST    = try(module.data[0].address, "")
    DB_PORT    = try(tostring(module.data[0].port), "")
    DB_NAME    = try(module.data[0].db_name, "")
    DB_USER    = try(module.data[0].username, "")
    DB_SSLMODE = "require"

    PUBLIC_BASE_URL  = module.web.url
    GITHUB_APP_ID    = var.github_app_id
    GITHUB_CLIENT_ID = var.github_client_id
  }

  deploy_files = {
    "deploy.sh"   = "${local.repo_root}/compose/deploy/deploy.sh"
    "compose.yml" = "${local.repo_root}/compose/deploy/compose.yml"
    "Caddyfile"   = "${local.repo_root}/compose/caddy/Caddyfile"
  }
}

resource "aws_s3_object" "deploy_files" {
  for_each = local.deploy_files

  bucket = module.ingest.raw_bucket_name
  key    = "${local.deploy_prefix}${each.key}"
  source = each.value
  etag   = filemd5(each.value)
}

resource "aws_s3_object" "app_env" {
  count = var.collect_enabled ? 1 : 0

  bucket       = module.ingest.raw_bucket_name
  key          = "${local.deploy_prefix}app.env"
  content_type = "text/plain"
  content = join("", [
    "# Terraform(infra/envs/prod/deploy.tf)이 생성. 비밀값 없음. 직접 고치지 말 것.\n",
    join("", [for k in sort(keys(local.app_env)) : "${k}=${local.app_env[k]}\n"]),
  ])
}

moved {
  from = aws_s3_object.app_env
  to   = aws_s3_object.app_env[0]
}
