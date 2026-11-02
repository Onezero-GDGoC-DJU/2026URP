#!/usr/bin/env bash
# SSM 비밀값 입력 (명세 13-3). 값을 화면/로그에 출력하지 않는다.
# 파라미터 껍데기는 Terraform(secrets 모듈)이 먼저 만들어 둬야 한다.
#
# 사용:
#   ./put-secret.sh webhook-secret            # 랜덤 생성 → SSM 저장 → 클립보드 복사 (GitHub App에 붙여넣기)
#   ./put-secret.sh github-app-key <pem경로>  # .pem 파일 내용 저장 (저장 후 로컬 파일 삭제 권장)
#   ./put-secret.sh github-client-secret      # 클립보드에 복사해 둔 값을 저장
#   ./put-secret.sh session-secret            # 랜덤 생성 → 저장
#   ./put-secret.sh origin-verify             # 랜덤 생성 → 저장
#   ./put-secret.sh admin-token               # 랜덤 생성 → 저장 (M1 GET /api/installations용)
#   ./put-secret.sh db-password               # 랜덤 생성 → 저장 → 클립보드 복사 (TF_VAR_db_password용)
#   ./put-secret.sh status                    # 각 파라미터가 아직 CHANGE_ME인지 확인 (값은 출력 안 함)
set -euo pipefail

PREFIX="/student-github-dashboard"
REGION="ap-northeast-2"

put() {
  local name="$1" value="$2"
  aws ssm put-parameter --region "$REGION" --name "$PREFIX/$name" \
    --type SecureString --overwrite --value "$value" >/dev/null
  echo "저장 완료: $PREFIX/$name"
}

to_clipboard() {
  if command -v clip >/dev/null 2>&1; then printf %s "$1" | clip
  elif command -v pbcopy >/dev/null 2>&1; then printf %s "$1" | pbcopy
  elif command -v xclip >/dev/null 2>&1; then printf %s "$1" | xclip -selection clipboard
  else echo "클립보드 도구 없음: 값을 복사하지 못했다" >&2; return 1
  fi
  echo "클립보드에 복사됨 (붙여넣은 뒤 다른 내용을 복사해 덮어쓸 것)"
}

from_clipboard() {
  if command -v powershell.exe >/dev/null 2>&1; then powershell.exe -NoProfile -Command Get-Clipboard | tr -d '\r\n'
  elif command -v pbpaste >/dev/null 2>&1; then pbpaste
  else xclip -selection clipboard -o
  fi
}

case "${1:-}" in
  webhook-secret|db-password)
    v="$(openssl rand -hex 32)"
    put "$1" "$v"
    to_clipboard "$v"
    ;;
  session-secret|origin-verify|admin-token)
    put "$1" "$(openssl rand -hex 32)"
    ;;
  github-app-key)
    pem="${2:?pem 파일 경로를 지정하라}"
    grep -q "BEGIN RSA PRIVATE KEY\|BEGIN PRIVATE KEY" "$pem" || { echo "PEM 형식이 아님: $pem" >&2; exit 1; }
    put "$1" "$(cat "$pem")"
    echo "로컬 파일을 지우려면: rm \"$pem\"   (repo 안에 두지 말 것)"
    ;;
  github-client-secret)
    v="$(from_clipboard)"
    [ ${#v} -ge 20 ] || { echo "클립보드 값이 너무 짧다. GitHub에서 client secret을 복사한 뒤 다시 실행" >&2; exit 1; }
    put "$1" "$v"
    ;;
  status)
    for n in webhook-secret github-app-key github-client-secret session-secret db-password origin-verify admin-token; do
      v="$(aws ssm get-parameter --region "$REGION" --name "$PREFIX/$n" --with-decryption \
            --query Parameter.Value --output text 2>/dev/null || echo "__MISSING__")"
      case "$v" in
        __MISSING__) s="없음 (terraform apply 필요)" ;;
        CHANGE_ME)   s="미입력 (CHANGE_ME)" ;;
        *)           s="입력됨 (${#v}자)" ;;
      esac
      printf '%-22s %s\n' "$n" "$s"
    done
    ;;
  *)
    sed -n '2,13p' "$0"; exit 1 ;;
esac
