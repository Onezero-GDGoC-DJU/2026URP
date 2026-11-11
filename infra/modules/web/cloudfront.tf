# CloudFront 하나로 웹과 API를 같은 주소에서 제공한다 (명세 4장 경로 규칙).
#
#   /api/*, /auth/*   → EC2(Caddy, HTTP 80). 모든 헤더/쿠키/쿼리 전달, 캐시 안 함, X-Origin-Verify 헤더 추가
#                       EC2가 없으면(app_origin_domain = "") S3 web으로 보낸다. 그 경로에는 파일이 없어 403이 바로 나오고,
#                       화면은 이것을 '서버가 쉬는 중'으로 본다 (web/src/App.jsx apiDown)
#   /data/public/*    → S3 web, 캐시 5분
#   그 외             → S3 web (SPA). 확장자 없는 경로는 /index.html (CloudFront Function)
#
# 커스텀 도메인 없음 → *.cloudfront.net 기본 인증서. 비용: 무료 한도(월 1TB, 1천만 요청) 안.

locals {
  s3_origin_id  = "s3-web"
  ec2_origin_id = "ec2-app"
  app_enabled   = var.app_origin_domain != ""

  # AWS 관리형 정책 ID (고정값)
  cache_disabled           = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad" # Managed-CachingDisabled
  cache_optimized          = "658327ea-f89d-4fab-a63d-7e88639e58f6" # Managed-CachingOptimized
  origin_request_all       = "33f36d7e-f396-46d9-90e0-52428a34d9dc" # Managed-AllViewerAndCloudFrontHeaders-2022-06 (CloudFront-Viewer-Address: 운영자 로그인 IP 제한)
  response_security_header = "67f7725c-6f97-4210-82d7-5512b31e9d03" # Managed-SecurityHeadersPolicy
}

# X-Origin-Verify 값. sgd가 SSM에 랜덤 생성해 둔 값을 읽는다 (CloudFront 설정에 들어가므로 state에도 남는다).
data "aws_ssm_parameter" "origin_verify" {
  name = var.origin_verify_param_name
}

resource "aws_cloudfront_origin_access_control" "web" {
  name                              = "${var.name_prefix}-web"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

resource "aws_cloudfront_cache_policy" "public_data" {
  name        = "${var.name_prefix}-public-data-5m"
  comment     = "data/public/*.json - 5 minutes"
  default_ttl = 300
  max_ttl     = 300
  min_ttl     = 0
  parameters_in_cache_key_and_forwarded_to_origin {
    enable_accept_encoding_gzip   = true
    enable_accept_encoding_brotli = true
    cookies_config {
      cookie_behavior = "none"
    }
    headers_config {
      header_behavior = "none"
    }
    query_strings_config {
      query_string_behavior = "none"
    }
  }
}

resource "aws_cloudfront_function" "spa" {
  name    = "${var.name_prefix}-spa-rewrite"
  runtime = "cloudfront-js-2.0"
  comment = "SPA - paths without a file extension go to index.html"
  publish = true
  code    = file("${path.module}/spa-rewrite.js")
}

resource "aws_cloudfront_distribution" "this" {
  enabled             = true
  comment             = var.name_prefix # sgd가 이 값으로 배포를 찾는다
  default_root_object = "index.html"
  price_class         = "PriceClass_200" # 한국 포함, 가장 비싼 리전 제외
  http_version        = "http2and3"
  is_ipv6_enabled     = true

  origin {
    origin_id                = local.s3_origin_id
    domain_name              = aws_s3_bucket.web.bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.web.id
  }

  dynamic "origin" {
    for_each = local.app_enabled ? [var.app_origin_domain] : []
    content {
      origin_id   = local.ec2_origin_id
      domain_name = origin.value
      custom_origin_config {
        http_port              = 80
        https_port             = 443
        origin_protocol_policy = "http-only" # 도메인이 없어 EC2에 인증서를 둘 수 없다. 보완: 보안그룹 + X-Origin-Verify
        origin_ssl_protocols   = ["TLSv1.2"]
        origin_read_timeout    = 30
      }
      custom_header {
        name  = "X-Origin-Verify"
        value = data.aws_ssm_parameter.origin_verify.value
      }
    }
  }

  default_cache_behavior {
    target_origin_id           = local.s3_origin_id
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD", "OPTIONS"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = local.cache_optimized
    response_headers_policy_id = local.response_security_header

    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.spa.arn
    }
  }

  dynamic "ordered_cache_behavior" {
    for_each = ["/api/*", "/auth/*"]
    content {
      path_pattern           = ordered_cache_behavior.value
      target_origin_id       = local.app_enabled ? local.ec2_origin_id : local.s3_origin_id
      viewer_protocol_policy = "redirect-to-https"
      # EC2가 없는 동안에는 읽기 요청만 받는다 (쓰기 요청이 S3까지 가지 않게)
      allowed_methods          = local.app_enabled ? ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"] : ["GET", "HEAD", "OPTIONS"]
      cached_methods           = ["GET", "HEAD"]
      compress                 = true
      cache_policy_id          = local.cache_disabled
      origin_request_policy_id = local.app_enabled ? local.origin_request_all : null
    }
  }

  ordered_cache_behavior {
    path_pattern               = "/data/public/*"
    target_origin_id           = local.s3_origin_id
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD", "OPTIONS"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = aws_cloudfront_cache_policy.public_data.id
    response_headers_policy_id = local.response_security_header
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = true
  }

  lifecycle {
    precondition {
      condition     = nonsensitive(data.aws_ssm_parameter.origin_verify.value != "CHANGE_ME")
      error_message = "SSM origin-verify가 아직 CHANGE_ME입니다. 'sgd up'(대상 aws)이 먼저 생성해야 합니다."
    }
  }
}
