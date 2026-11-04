#!/bin/bash
# EC2 배포 스크립트 (root로 실행). 부팅 때마다 sgd-deploy.service가 실행하고, 'sgd aws deploy'로 수동 실행한다.
#   1. S3 deploy/ 번들 받기 (app.env, compose.yml, Caddyfile)
#   2. SSM 비밀값을 /opt/sgd/secrets/ 파일로 (화면/로그에 출력하지 않음)
#   3. api 네트워크 → IMDS 차단 (api는 AWS 자격증명 없음, 결정 0002)
#   4. 이미지 pull, compose up. 이미지가 아직 없는 서비스는 건너뛴다 (worker 미배포 상태에서도 caddy/api는 뜬다)
set -euo pipefail
. /etc/sgd/sgd.conf   # RAW_BUCKET, NAME_PREFIX, AWS_REGION (user_data가 작성)

DIR=/opt/sgd
API_SUBNET=172.30.1.0/24
export AWS_REGION AWS_DEFAULT_REGION="$AWS_REGION"
log() { echo "[sgd-deploy] $*"; }

mkdir -p "$DIR/secrets"
chmod 700 "$DIR/secrets"
cd "$DIR"

# 1. 번들. 최초 apply 직후에는 app.env가 CloudFront 생성 뒤에 올라오므로 기다린다.
for i in $(seq 1 45); do
  if aws s3 cp "s3://$RAW_BUCKET/deploy/app.env" app.env.new --only-show-errors 2>/dev/null; then break; fi
  log "app.env 대기 중 ($i)"; sleep 20
done
[ -f app.env.new ] || { log "app.env를 받지 못함"; exit 1; }
mv app.env.new app.env
for f in compose.yml Caddyfile; do
  aws s3 cp "s3://$RAW_BUCKET/deploy/$f" "$f" --only-show-errors
done

# 2. 비밀값
param() {
  aws ssm get-parameter --name "/$NAME_PREFIX/$1" --with-decryption --query Parameter.Value --output text
}
umask 077
ORIGIN_VERIFY=$(param origin-verify)
DB_PASSWORD=$(param db-password)
if [ "$ORIGIN_VERIFY" = "CHANGE_ME" ] || [ "$DB_PASSWORD" = "CHANGE_ME" ]; then
  log "SSM origin-verify/db-password가 비어 있음 → PC에서 'sgd up'(대상 aws)"; exit 1
fi
printf 'ORIGIN_VERIFY=%s\n' "$ORIGIN_VERIFY" > secrets/caddy.env
printf 'DB_PASSWORD=%s\nSESSION_SECRET=%s\nGITHUB_CLIENT_SECRET=%s\nADMIN_TOKEN=%s\n' \
  "$DB_PASSWORD" "$(param session-secret)" "$(param github-client-secret)" "$(param admin-token)" > secrets/api.env
printf 'DB_PASSWORD=%s\n' "$DB_PASSWORD" > secrets/worker.env
param github-app-key > secrets/github-app-key.pem
# 컨테이너 안의 비루트 사용자가 읽을 수 있게 파일만 444 (디렉터리는 700이라 호스트의 다른 사용자는 못 읽음)
chmod 444 secrets/github-app-key.pem
umask 022
unset ORIGIN_VERIFY DB_PASSWORD

# 3. api 대역 → IMDS 차단 (DOCKER-USER 체인은 docker가 만든다)
if ! iptables -C DOCKER-USER -s "$API_SUBNET" -d 169.254.169.254/32 -j REJECT 2>/dev/null; then
  iptables -I DOCKER-USER -s "$API_SUBNET" -d 169.254.169.254/32 -j REJECT
  log "IMDS 차단 규칙 추가 ($API_SUBNET)"
fi

# 4. 기동
dc() { docker compose -p sgd --env-file app.env -f compose.yml "$@"; }
services=(caddy)
for svc in api worker; do
  if dc pull --quiet "$svc"; then
    services+=("$svc")
  elif docker image inspect "$(dc config --images "$svc" 2>/dev/null | head -1)" >/dev/null 2>&1; then
    log "경고: $svc 이미지 pull 실패, 기존 이미지로 기동"; services+=("$svc")
  else
    log "경고: $svc 이미지 없음 (GHCR에 아직 push되지 않았거나 비공개) → 건너뜀"
  fi
done
dc pull --quiet caddy
dc up -d --remove-orphans "${services[@]}"
docker image prune -f >/dev/null
log "완료: ${services[*]} ($(grep '^APP_VERSION=' app.env))"
