"""출력, 입력, 실행, HTTP 도우미 (표준 라이브러리만 사용)."""

import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None


def _c(code, text):
    return f"\033[{code}m{text}\033[0m" if _COLOR else text


def title(text):
    print("\n" + _c("1;36", f"▶ {text}"))


def ok(text):
    print(_c("32", "  ✔ ") + text)


def warn(text):
    print(_c("33", "  ! ") + text)


def fail(text):
    print(_c("31", "  ✘ ") + text)


def info(text):
    print("    " + text)


class Abort(Exception):
    """사용자에게 메시지를 보여주고 종료한다."""


def ask(prompt, default=None):
    suffix = f" [{default}]" if default else ""
    try:
        value = input(f"  ? {prompt}{suffix}: ").strip()
    except EOFError:
        value = ""
    return value or (default or "")


def confirm(prompt, strong=False):
    """strong=True면 'yes'를 직접 입력해야 진행한다."""
    hint = "'yes' 입력" if strong else "y/N"
    answer = ask(f"{prompt} ({hint})").lower()
    return answer == "yes" if strong else answer in ("y", "yes")


def run(cmd, cwd=None, env=None, check=True, capture=False):
    full_env = {**os.environ, **(env or {})}
    result = subprocess.run(
        cmd, cwd=cwd, env=full_env, text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )
    if check and result.returncode != 0:
        detail = (result.stderr or "").strip() if capture else ""
        raise Abort(f"명령 실패 ({result.returncode}): {' '.join(map(str, cmd))}\n{detail}")
    return result


def http(method, url, body=None, headers=None, timeout=15):
    """(status, headers, body bytes). HTTP 오류도 예외 없이 돌려준다."""
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def wait_http_ok(url, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            status, _, _ = http("GET", url, timeout=3)
            if status == 200:
                return True
        except OSError:
            pass
        time.sleep(1)
    return False
