"""운영자 비밀번호·OTP 순수 함수 (DB 없이)."""

from datetime import date, datetime, timezone

import pytest

from backend.api import operators


def test_password_hash_roundtrip_and_salt():
    stored = operators.hash_password("Correct-Horse-9")
    assert stored.startswith("scrypt$15$8$1$") and "Correct-Horse-9" not in stored
    assert operators.verify_password("Correct-Horse-9", stored)
    assert not operators.verify_password("correct-horse-9", stored)
    assert operators.hash_password("Correct-Horse-9") != stored  # 소금이 다르다
    assert not operators.verify_password("x", "garbage") and not operators.verify_password("x", "md5$1$2$3$4$5")


@pytest.mark.parametrize("password, expected", [
    ("Short-1", "12자 이상"),
    ("alllowercaseletters", "3가지 이상"),
    ("Admin-Super-1234", "ID를"),
    ("Aaaaa-1234-bcde", "4번"),
    ("Password123!", "흔한"),
])
def test_password_rules(password, expected):
    problems = operators.password_problems(password, "admin")
    assert any(expected in problem for problem in problems), problems


def test_good_password_and_reuse():
    current = operators.hash_password("Old-Password-2026")
    assert operators.password_problems("New-Password-2026!", "superadmin", current) == []
    assert any("지금 비밀번호" in p for p in operators.password_problems("Old-Password-2026", "superadmin", current))


def test_temp_password_is_strong():
    for _ in range(50):
        password = operators.temp_password()
        assert len(password) == 16 and operators.password_problems(password, "someone") == []


def test_totp_rfc6238_vector_and_replay():
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # RFC 6238 부록 B의 SHA-1 키 "12345678901234567890"
    assert operators.totp_code(secret, 1) == "287082"          # T=59 → 94287082의 뒤 6자리
    assert operators.totp_code(secret, 37037036) == "081804"   # T=1111111109 → 07081804
    assert operators.verify_totp(secret, "287082", now=59) == 1
    assert operators.verify_totp(secret, "287082", last_step=1, now=59) is None  # 같은 단계 재사용 금지
    assert operators.verify_totp(secret, "287082", now=59 + 30) == 1            # 앞 1단계까지 허용
    assert operators.verify_totp(secret, "287082", now=59 + 90) is None
    assert operators.verify_totp(secret, "28708", now=59) is None


def test_secret_encryption(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "test-session-secret-0123456789")
    secret = operators.new_totp_secret()
    stored = operators.encrypt_secret(secret)
    assert secret not in stored and operators.decrypt_secret(stored) == secret
    monkeypatch.setenv("SESSION_SECRET", "another-session-secret-98765")
    assert operators.decrypt_secret(stored) is None  # 키가 바뀌면 복호화 안 됨 → OTP 초기화 필요


def test_otpauth_uri_and_username_rule():
    uri = operators.otpauth_uri("superadmin", "ABC")
    assert uri.startswith("otpauth://totp/student-github-dashboard%3Asuperadmin?") and "secret=ABC" in uri
    assert operators.username_ok("sw-admin.01") and not operators.username_ok("Admin") and not operators.username_ok("ab")


def test_expiry_is_the_next_midnight_in_korea_within_three_years():
    late = datetime(2026, 11, 5, 14, 59, 59, tzinfo=timezone.utc)  # 한국 11/5 23:59:59
    assert operators.expiry_at(date(2026, 11, 5), now=late) == datetime(2026, 11, 5, 15, 0, tzinfo=timezone.utc)
    assert operators.expiry_at(date(2026, 11, 4), now=late) is None  # 어제
    midnight = datetime(2026, 11, 5, 15, 0, tzinfo=timezone.utc)  # 한국 11/6 0시: 이제 11/5는 어제
    assert operators.expiry_at(date(2026, 11, 5), now=midnight) is None
    assert operators.expiry_at(date(2029, 11, 6), now=midnight) == datetime(2029, 11, 6, 15, 0, tzinfo=timezone.utc)
    assert operators.expiry_at(date(2029, 11, 7), now=midnight) is None  # 3년 넘음
    leap = datetime(2028, 2, 29, 3, 0, tzinfo=timezone.utc)
    assert operators.expiry_at(date(2031, 2, 28), now=leap) is not None
    assert operators.expiry_at(date(2031, 3, 1), now=leap) is None
