"""임시 api stub. 실제 api(C)가 들어오기 전까지 CloudFront → Caddy → api 경로가 동작하는지만 보여준다."""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Api(BaseHTTPRequestHandler):
    def _json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle(self):
        path = self.path.split("?", 1)[0]
        if self.command == "GET" and path == "/api/health":
            self._json(200, {"status": "ok", "component": "api-stub"})
        elif self.command == "GET" and path == "/api/version":
            self._json(200, {"version": os.environ.get("APP_VERSION", "unknown"), "stub": True})
        else:
            self._json(501, {"message": "not implemented (api stub). backend/api 구현으로 교체 예정"})

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _handle


if __name__ == "__main__":
    print("api stub listening on :8080")
    ThreadingHTTPServer(("0.0.0.0", 8080), Api).serve_forever()
