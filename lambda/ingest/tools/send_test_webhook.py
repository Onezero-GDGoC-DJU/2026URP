"""배포된 수신부에 서명된 테스트 요청을 보낸다 (T1, T7 확인용).

사용:
  python send_test_webhook.py <webhook_url> <secret> <payload.json> [--event installation] [--delivery <id>]

같은 --delivery로 두 번 보내면 재전송(멱등성, 6-2 #5) 시험이 된다.
"""

import argparse
import hashlib
import hmac
import urllib.error
import urllib.request
import uuid


def main():
    p = argparse.ArgumentParser()
    p.add_argument("url")
    p.add_argument("secret")
    p.add_argument("payload")
    p.add_argument("--event", default="installation")
    p.add_argument("--delivery", default=None)
    args = p.parse_args()

    with open(args.payload, "rb") as f:
        body = f.read()
    delivery = args.delivery or str(uuid.uuid4())
    signature = "sha256=" + hmac.new(args.secret.encode(), body, hashlib.sha256).hexdigest()

    req = urllib.request.Request(
        args.url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Event": args.event,
            "X-GitHub-Delivery": delivery,
            "X-Hub-Signature-256": signature,
            "User-Agent": "student-github-dashboard-test-sender",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            print(resp.status, resp.read().decode(), f"delivery={delivery}")
    except urllib.error.HTTPError as e:
        print(e.code, e.read().decode(), f"delivery={delivery}")


if __name__ == "__main__":
    main()
