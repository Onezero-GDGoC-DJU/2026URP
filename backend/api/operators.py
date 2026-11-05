"""운영자 ID 계정: 비밀번호, OTP(TOTP), 세션 토큰.

- 비밀번호는 scrypt 해시만 저장한다 (원문·임시 비밀번호도 저장하지 않음). 비교는 상수 시간.
- OTP는 RFC 6238 TOTP (SHA-1, 6자리, 30초, 앞뒤 1단계 허용, 같은 단계 재사용 금지).
  비밀키는 SESSION_SECRET에서 만든 키로 AES-GCM 암호화해 저장한다 (DB만 새어도 OTP를 만들 수 없게).
- 세션 토큰은 쿠키로만 주고, DB에는 SHA-256만 둔다.
"""

import base64
import hashlib
import hmac
import os
import re
import secrets
import string
import struct
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

LOCK_AFTER = 5                 # 연속 실패 5번이면
LOCK_SECONDS = 15 * 60         # 15분 잠금
IP_LIMIT = 20                  # 한 IP에서 15분 동안 실패 20번이면 잠시 막음
IP_WINDOW_SECONDS = 15 * 60
SESSION_SECONDS = 8 * 3600     # 로그인 8시간 뒤 끝
IDLE_SECONDS = 30 * 60         # 30분 동안 요청이 없으면 끝
PENDING_SECONDS = 15 * 60      # 비밀번호 변경·OTP 단계는 15분 안에 끝내야 함
TEMP_PASSWORD_SECONDS = 72 * 3600
EXPIRY_YEARS = 3               # 계정 사용 기한은 오늘부터 3년 안
KST = timezone(timedelta(hours=9))  # 한국 시간 (서머타임 없음)
USERNAME_RE = re.compile(r"^[a-z][a-z0-9._-]{3,31}$")
ISSUER = "student-github-dashboard"

_SCRYPT = {"n": 2**15, "r": 8, "p": 1, "dklen": 32, "maxmem": 64 * 1024 * 1024}
# scrypt 하나가 약 32MiB를 쓴다. 로그인 요청이 몰려도 서버 메모리를 다 쓰지 않게 동시에 4개까지만 계산한다
_HASH_SLOTS = threading.BoundedSemaphore(4)

# 흔한 비밀번호 일부 (규칙을 통과하는 조합 위주)
COMMON = {"password123!", "p@ssw0rd1234", "qwer1234!@#$", "admin1234!@#", "1q2w3e4r!@#$", "welcome123!@",
          "passw0rd!234", "abcd1234!@#$", "iloveyou123!", "changeme123!", "password1234", "qwerty123456",
          "qwerty123!@#", "1q2w3e4r5t6y", "asdf1234!@#$", "zxcv1234!@#$", "admin123456!", "letmein12345",
          "dragon123456", "football1234", "baseball1234", "sunshine1234", "princess1234", "superman1234",
          "trustno1!234", "q1w2e3r4t5y6", "!qaz2wsx3edc", "1qaz2wsx3edc", "qazwsx123456", "a1b2c3d4e5f6"}


# ---------------------------------------------------------------- 비밀번호

def hash_password(password):
    salt = secrets.token_bytes(16)
    with _HASH_SLOTS:
        digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return "scrypt$15$8$1$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


DUMMY_HASH = hash_password(secrets.token_urlsafe(16))  # 없는 ID에도 같은 시간이 걸리게


def verify_password(password, stored):
    try:
        scheme, log_n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        if (int(log_n), int(r), int(p)) != (15, 8, 1):  # 저장된 값이 해시 비용을 키우지 못하게
            return False
        with _HASH_SLOTS:
            actual = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=2 ** int(log_n), r=int(r),
                                    p=int(p), dklen=len(base64.b64decode(digest)), maxmem=_SCRYPT["maxmem"])
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, base64.b64decode(digest))


def password_problems(password, username, current_hash=None):
    """보안 조건 (지키지 않은 것을 한국어 문장 목록으로)."""
    problems = []
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        return ["비밀번호는 12자 이상 128자 이하여야 합니다."]
    kinds = sum(bool(re.search(pattern, password)) for pattern in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]"))
    if kinds < 3:
        problems.append("영문 소문자, 대문자, 숫자, 특수문자 중 3가지 이상을 섞어야 합니다.")
    if username and username.lower() in password.lower():
        problems.append("비밀번호에 ID를 넣을 수 없습니다.")
    if re.search(r"(.)\1\1\1", password):
        problems.append("같은 문자를 4번 이상 이어 쓸 수 없습니다.")
    if password.lower() in COMMON:
        problems.append("너무 흔한 비밀번호입니다.")
    if current_hash and verify_password(password, current_hash):
        problems.append("지금 비밀번호와 다르게 정해야 합니다.")
    return problems


def temp_password():
    """임시 비밀번호 16자 (헷갈리는 글자 제외, 문자 종류 4가지 모두 포함)."""
    pools = ["abcdefghjkmnpqrstuvwxyz", "ABCDEFGHJKMNPQRSTUVWXYZ", "23456789", "!@#$%^&*-_=+"]
    chars = [secrets.choice(pool) for pool in pools]
    everything = "".join(pools)
    chars += [secrets.choice(everything) for _ in range(12)]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


# ---------------------------------------------------------------- OTP (TOTP)

def new_totp_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def totp_code(secret, step):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{value % 1_000_000:06d}"


def verify_totp(secret, code, last_step=None, now=None):
    """맞으면 쓴 시간 단계, 틀리거나 이미 쓴 단계면 None."""
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code.strip()):
        return None
    code = code.strip()
    current = int((now if now is not None else time.time()) // 30)
    for step in (current - 1, current, current + 1):
        if last_step is not None and step <= last_step:
            continue
        if hmac.compare_digest(totp_code(secret, step), code):
            return step
    return None


def otpauth_uri(username, secret):
    label = urllib.parse.quote(f"{ISSUER}:{username}")
    query = urllib.parse.urlencode({"secret": secret, "issuer": ISSUER, "algorithm": "SHA1",
                                    "digits": 6, "period": 30})
    return f"otpauth://totp/{label}?{query}"


def _secret_key():
    value = os.environ.get("SESSION_SECRET", "")
    if len(value) < 16:
        raise RuntimeError("SESSION_SECRET not set")
    return hmac.new(value.encode(), b"operator-totp-secret-v1", hashlib.sha256).digest()


def encrypt_secret(secret):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = secrets.token_bytes(12)
    return base64.b64encode(nonce + AESGCM(_secret_key()).encrypt(nonce, secret.encode(), b"totp")).decode()


def decrypt_secret(stored):
    """복호화가 안 되면 None (SESSION_SECRET이 바뀐 경우 등) → OTP 초기화가 필요하다."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    try:
        raw = base64.b64decode(stored)
        return AESGCM(_secret_key()).decrypt(raw[:12], raw[12:], b"totp").decode()
    except (InvalidTag, ValueError, TypeError):
        return None


# ---------------------------------------------------------------- 세션 토큰

def new_session_token():
    token = secrets.token_urlsafe(32)
    return token, token_hash(token)


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def username_ok(username):
    return isinstance(username, str) and bool(USERNAME_RE.fullmatch(username))


def expiry_at(last_day, now=None):
    """계정 사용 기한: 마지막 사용일(한국 시간 날짜) → 그다음 날 0시(KST). 이 시각부터 로그인할 수 없다.
    마지막 사용일이 오늘(한국 시간)부터 3년 안이 아니면 None."""
    today = (now or datetime.now(timezone.utc)).astimezone(KST).date()
    try:
        limit = today.replace(year=today.year + EXPIRY_YEARS)
    except ValueError:  # 2월 29일
        limit = today.replace(year=today.year + EXPIRY_YEARS, day=28)
    if not today <= last_day <= limit:
        return None
    end = last_day + timedelta(days=1)
    return datetime(end.year, end.month, end.day, tzinfo=KST)


def alphabet_ok(password):
    return all(ch in string.printable and ch not in "\t\n\r\x0b\x0c" for ch in password)
