"""SPA 빌드 결과를 S3 web 버킷에 올린다 (local: moto, aws: 실제 S3 + CloudFront 무효화).

data/public/ 아래(워커가 만드는 공개 JSON)는 건드리지 않는다.
"""

import mimetypes
from pathlib import Path

from . import config
from .targets import TargetNotReady, load_target
from .util import Abort, info, ok, title, warn

PROTECTED_PREFIX = "data/"
mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("application/manifest+json", ".webmanifest")


def _cache_control(key):
    if key.endswith(".html"):
        return "no-cache"                                   # 배포 즉시 새 버전
    if key.startswith("assets/"):
        return "public, max-age=31536000, immutable"        # 빌드 도구가 파일명에 해시를 붙이는 폴더
    return "public, max-age=300"


def deploy(target, src=None):
    root = Path(src) if src else config.WEB_DIST
    if not root.is_absolute():
        root = config.REPO / root
    if not (root / "index.html").exists():
        raise Abort(f"{root.relative_to(config.REPO) if root.is_relative_to(config.REPO) else root}/index.html 없음 "
                    f"→ 먼저 웹을 빌드하세요 (web/README.md)")
    try:
        t = load_target(target)
    except TargetNotReady as e:
        raise Abort(str(e))

    bucket = f"{config.PREFIX}-web"
    s3 = t.client("s3")
    title(f"웹 배포 → s3://{bucket} ({target})")

    files = {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file()}
    bad = [k for k in files if k.startswith(PROTECTED_PREFIX)]
    if bad:
        raise Abort(f"웹 빌드에 data/ 폴더가 있으면 안 됩니다 (공개 JSON 자리): {bad[:3]}")

    for key, path in sorted(files.items()):
        ctype = mimetypes.guess_type(key)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        s3.put_object(Bucket=bucket, Key=key, Body=path.read_bytes(),
                      ContentType=ctype, CacheControl=_cache_control(key))
    ok(f"{len(files)}개 파일 업로드")

    stale = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            if key not in files and not key.startswith(PROTECTED_PREFIX):
                stale.append({"Key": key})
    for i in range(0, len(stale), 1000):
        s3.delete_objects(Bucket=bucket, Delete={"Objects": stale[i:i + 1000]})
    if stale:
        ok(f"이전 파일 {len(stale)}개 삭제")

    if target == "aws":
        _invalidate(t)
    url = f"http://localhost:{config.LOCAL_PORTS['edge']}" if target == "local" else t.edge_url
    info(f"확인: {url or '(CloudFront 없음)'}")


def _invalidate(t):
    import time

    cf = t.client("cloudfront")
    for d in cf.list_distributions().get("DistributionList", {}).get("Items", []):
        if d.get("Comment") == config.PREFIX:
            cf.create_invalidation(DistributionId=d["Id"], InvalidationBatch={
                "Paths": {"Quantity": 1, "Items": ["/*"]}, "CallerReference": str(time.time())})
            ok("CloudFront 캐시 무효화 요청 (1~2분)")
            return
    warn("CloudFront 배포를 찾지 못함 (web 모듈 apply 전)")
