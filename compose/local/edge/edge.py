"""CloudFront 대역 (명세 4장 경로 규칙).

  /api/*, /auth/*   → EC2(Caddy). 모든 헤더/쿠키 전달, X-Origin-Verify 추가, 캐시 없음
  /data/public/*    → S3 web
  그 외             → S3 web (SPA). 확장자 없는 경로는 index.html, index.html도 없으면 안내 페이지

S3는 CloudFront OAC처럼 서명된 요청(boto3)으로 읽는다. 버킷은 공개되어 있지 않다.
"""

import http.client
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

import boto3
from botocore.exceptions import ClientError

ORIGIN = urlsplit(os.environ["ORIGIN_URL"])
WEB_BUCKET = os.environ["WEB_BUCKET"]
s3 = boto3.client("s3")
ORIGIN_VERIFY = os.environ["ORIGIN_VERIFY"]
HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
              "trailers", "transfer-encoding", "upgrade", "host", "content-length"}

PLACEHOLDER = """<!doctype html><meta charset="utf-8"><title>student-github-dashboard (local)</title>
<h1>웹(SPA) 미배포</h1><p>로컬 CloudFront 대역은 동작 중입니다. web 빌드를 S3 web 버킷에 올리면 여기에 표시됩니다.</p>
<p><a href="/api/health">/api/health</a></p>"""


def _forward(parsed, method, path, headers, body):
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=30)
    try:
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.getheaders(), resp.read()
    finally:
        conn.close()


def _s3_get(key):
    try:
        obj = s3.get_object(Bucket=WEB_BUCKET, Key=key)
    except ClientError:
        return None
    headers = [("Content-Type", obj.get("ContentType", "application/octet-stream"))]
    if obj.get("CacheControl"):
        headers.append(("Cache-Control", obj["CacheControl"]))
    return headers, obj["Body"].read()


class Edge(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _reply(self, status, headers, body):
        self.send_response(status)
        for k, v in headers:
            if k.lower() not in HOP_BY_HOP:
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _handle(self):
        path = self.path
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None

        try:
            if path.startswith(("/api/", "/auth/")) or path in ("/api", "/auth"):
                headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
                headers.update({
                    "Host": self.headers.get("Host", "localhost"),
                    "X-Origin-Verify": ORIGIN_VERIFY,
                    "X-Forwarded-For": self.client_address[0],
                    "X-Forwarded-Proto": "http",
                })
                self._reply(*_forward(ORIGIN, self.command, path, headers, body))
                return

            if self.command not in ("GET", "HEAD"):
                self._reply(405, [("Content-Type", "text/plain")], b"method not allowed")
                return

            key = unquote(path.split("?", 1)[0]).lstrip("/") or "index.html"
            last = key.rsplit("/", 1)[-1]
            if "." not in last and not key.startswith("data/"):
                key = "index.html"  # CloudFront Function(spa-rewrite.js)과 같은 규칙
            found = _s3_get(key)
            if found:
                self._reply(200, *found)
            elif key == "index.html":
                self._reply(200, [("Content-Type", "text/html; charset=utf-8")], PLACEHOLDER.encode())
            else:
                self._reply(403, [("Content-Type", "text/plain")], b"not found")  # S3+OAC는 없는 키에 403
        except OSError as e:
            self._reply(502, [("Content-Type", "text/plain")], f"bad gateway: {e}".encode())

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = _handle

    def log_message(self, fmt, *args):
        sys.stderr.write("edge %s\n" % (fmt % args))


if __name__ == "__main__":
    print("edge (CloudFront 대역) listening on :8000")
    ThreadingHTTPServer(("0.0.0.0", 8000), Edge).serve_forever()
