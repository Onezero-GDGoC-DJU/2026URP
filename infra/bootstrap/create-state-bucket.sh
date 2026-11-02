#!/usr/bin/env bash
# Terraform state 버킷 1회 생성 (명세 13-1). 이미 있으면 설정만 다시 맞춘다.
# 사용: ./create-state-bucket.sh [버킷명]   (기본 student-github-dashboard-tfstate-<계정ID>)
# 보통은 `sgd up`(대상 aws)이 같은 일을 자동으로 한다. 이 스크립트는 수동 복구용.
set -euo pipefail

BUCKET="${1:-student-github-dashboard-tfstate-$(aws sts get-caller-identity --query Account --output text)}"
REGION="ap-northeast-2"

if aws s3api head-bucket --bucket "$BUCKET" 2>/dev/null; then
  echo "버킷 $BUCKET 이미 존재 → 설정만 적용"
else
  aws s3api create-bucket \
    --bucket "$BUCKET" \
    --region "$REGION" \
    --create-bucket-configuration LocationConstraint="$REGION"
fi

aws s3api put-public-access-block --bucket "$BUCKET" \
  --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true

aws s3api put-bucket-versioning --bucket "$BUCKET" \
  --versioning-configuration Status=Enabled

aws s3api put-bucket-encryption --bucket "$BUCKET" \
  --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'

# 버저닝 ON이라 옛 state 버전이 쌓이므로 30일 지난 비현재 버전은 정리
aws s3api put-bucket-lifecycle-configuration --bucket "$BUCKET" \
  --lifecycle-configuration \
  '{"Rules":[{"ID":"expire-old-state","Status":"Enabled","Filter":{},"NoncurrentVersionExpiration":{"NoncurrentDays":30},"AbortIncompleteMultipartUpload":{"DaysAfterInitiation":7}}]}'

aws s3api put-bucket-tagging --bucket "$BUCKET" \
  --tagging 'TagSet=[{Key=project,Value=student-github-dashboard}]'

echo "완료: s3://$BUCKET ($REGION)"
