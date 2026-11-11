"""sgd: student-github-dashboard 개발 도구.

  sgd                         메뉴
  sgd use local|aws           기본 대상 전환 (이후 up/test/send/status가 이 대상으로 동작)
  sgd up                      대상 환경 준비 (local: 전체 스택 기동 / aws: 초기 세팅 자동)
  sgd status                  대상 상태
  sgd test [unit|e2e|all]     테스트 (기본 all). --target으로 일회성 지정 가능
  sgd send <fixture> [...]    샘플 이벤트 전송 (예: sgd send installation.created)
  sgd check m1 [--installation <id>]  M1 시연 기준(명세 6-2) 점검 + 증빙 표(.sgd/evidence/)
  sgd down [-v]               로컬 스택 종료 (-v: DB 데이터까지 삭제)
  sgd logs [서비스] [-f]       로컬 로그
  sgd web deploy [폴더]        SPA 빌드(기본 web/dist)를 S3 web에 올림 (aws면 CloudFront 무효화)
  sgd db contract|reset|psql  로컬 DB: 계약 스키마 생성 / 비우기 / 접속
  sgd admin add|remove|list   관리자 지정 (GitHub 로그인 기준, --target aws 가능)
  sgd admin delete <login>    GitHub 계정의 가입 정보 삭제 (다시 로그인하면 새로 가입)
  sgd admin bootstrap <id>    첫 최고관리자 ID 계정 (임시 비밀번호 한 번 표시)
  sgd admin reset <id>        운영자 ID 계정 비상 복구 (새 임시 비밀번호, OTP 초기화)
  sgd app list                GitHub App이 설치된 계정 목록 (App 키는 SSM에서)
  sgd app uninstall <번호>     그 설치를 App 소유자 권한으로 삭제 (계정 이름을 입력해 확인)
  sgd aws login               AWS 자격증명 입력
  sgd aws secret <이름> [파일]  비밀값 입력 (github-app-key, github-client-secret 등)
  sgd aws show github         GitHub App 설정에 넣을 주소 (Webhook, Callback, Setup)
  sgd aws show webhook-secret GitHub App에 넣을 webhook secret 표시
  sgd aws deploy [--version v0.2.0]   EC2 재배포 (버전을 주면 tfvars 변경 + apply 후 배포)
  sgd aws pause               EC2와 RDS 끄기 (비용 줄이기. 지우지 않음. 수신과 안내 화면은 계속 동작)
  sgd aws resume              RDS와 EC2 다시 켜기 (api가 응답할 때까지 확인)
  sgd aws backup              운영 DB를 .sgd/backup/에 내려받고 복원 시험까지 한다 (EC2·RDS가 켜져 있어야 함)
  sgd aws restore [파일] [--check]   백업을 운영 DB에 복원 (--check: 임시 DB에 복원해 확인만)
  sgd aws close               백업한 뒤 EC2, 퍼블릭 IP, RDS 삭제 (비용 0. 수신과 안내 화면은 계속 동작)
  sgd aws open                EC2, 퍼블릭 IP, RDS를 다시 만들고 가장 최근 백업을 복원
"""

import argparse
import json
import subprocess
import sys

from . import admin, app, aws, check, config, db, local, web
from .targets import TargetNotReady, load_target, local_target
from .util import Abort, _c, ask, fail, info, ok, title, warn


# ---------------------------------------------------------------- 대상 전환

def cmd_use(target):
    if target not in config.TARGETS:
        raise Abort(f"대상은 {' 또는 '.join(config.TARGETS)}")
    config.set_target(target)
    ok(f"기본 대상 → {target}")
    write_env_active(target)


def write_env_active(target):
    """내 PC(IDE)에서 실행하는 api/worker가 읽을 환경변수 파일 (.env.active, 커밋 안 됨)."""
    lines = [f"# sgd use {target} 로 생성됨. IDE 실행 구성에서 이 파일을 환경변수로 불러오세요.", f"SGD_TARGET={target}"]
    if target == "local":
        t = local_target(host="localhost")
        lines += [
            f"AWS_ENDPOINT_URL={t.endpoint_url}",
            "AWS_ACCESS_KEY_ID=test",
            "AWS_SECRET_ACCESS_KEY=test",
            f"AWS_REGION={config.REGION}",
            f"QUEUE_URL={t.queue_url}",
            f"RAW_BUCKET={t.raw_bucket}",
            f"WEB_BUCKET={config.PREFIX}-web",
            "DB_HOST=localhost",
            f"DB_PORT={config.LOCAL_PORTS['postgres']}",
            f"DB_NAME={config.LOCAL_DB['dbname']}",
            f"DB_USER={config.LOCAL_DB['user']}",
            f"DB_PASSWORD={config.LOCAL_DB['password']}",
            "DB_SSLMODE=disable",
            "APP_VERSION=v0.0.0-local",
            "PUBLIC_BASE_URL=http://localhost:8000",
            f"ADMIN_TOKEN={config.LOCAL_ADMIN_TOKEN}",
            "SESSION_SECRET=local-session-secret-not-for-production",
            "# App 키 파일: 저장소 루트 기준 경로. IDE 작업 폴더가 다르면 절대경로로 바꿀 것",
            "GITHUB_APP_PRIVATE_KEY_FILE=.sgd/local/github-app-key.pem",
            "# 아래는 .sgd/local/github.env에서 복사됨",
        ]
        local.ensure_github_files()
        lines += [f"{k}={v}" for k, v in local.read_github_env().items()]
    else:
        try:
            t = load_target("aws")
            lines += [
                f"AWS_REGION={config.REGION}",
                "# 자격증명은 ~/.aws (AWS_PROFILE)에서 읽는다. 키를 이 파일에 쓰지 말 것.",
                f"QUEUE_URL={t.queue_url}",
                f"RAW_BUCKET={t.raw_bucket}",
                f"WEB_BUCKET={config.PREFIX}-web",
                "# RDS는 VPC 내부라 내 PC에서 직접 접속할 수 없다. DB가 필요한 작업은 local 대상에서.",
            ]
        except TargetNotReady as e:
            lines.append(f"# AWS 준비 안 됨: {e}")
            warn(str(e))
    config.ENV_ACTIVE_FILE.write_text("\n".join(lines) + "\n")
    ok(f".env.active 갱신 (IDE에서 실행하는 api/worker용)")


# ---------------------------------------------------------------- up / status / down

def cmd_up(target, args):
    if target == "local":
        local.up(dev_api=args.dev_api, dev_worker=args.dev_worker)
    else:
        aws.setup(auto_yes=args.yes, email=args.email)
    write_env_active(target)


def cmd_status(target):
    info(f"현재 대상: {target}")
    if target == "local":
        if local.status():
            local.print_endpoints()
    else:
        aws.status()


# ---------------------------------------------------------------- test / send

UNIT_PATHS = ["lambda/ingest/tests", "tools/sgd/tests", "tests/contracts"]
E2E_PATHS = ["tests/e2e"]


def cmd_test(target, kind="all", extra=None):
    paths = {"unit": UNIT_PATHS, "e2e": E2E_PATHS, "all": UNIT_PATHS + E2E_PATHS}[kind]
    if kind != "unit":
        title(f"E2E 대상: {target}")
        if target == "local" and not local.is_running():
            raise Abort("로컬 스택이 꺼져 있음 → 'sgd up'")
        if target == "aws":
            try:
                load_target("aws")
            except TargetNotReady as e:
                raise Abort(str(e))
    cmd = [sys.executable, "-m", "pytest", "-v", "-rs", "-p", "no:cacheprovider", *paths, *(extra or [])]
    rc = subprocess.call(cmd, cwd=config.REPO, env={**__import__("os").environ, "SGD_TARGET": target})
    if rc != 0:
        raise Abort(f"테스트 실패 (exit {rc})")


def list_fixtures():
    return sorted(p.stem for p in config.FIXTURES.glob("*.json"))


def cmd_send(target, fixture, event=None, delivery=None, bad_signature=False):
    path = config.FIXTURES / f"{fixture.removesuffix('.json')}.json"
    if not path.exists():
        raise Abort(f"fixture 없음: {fixture}\n  가능: {', '.join(list_fixtures())}")
    event = event or path.stem.split(".")[0]
    try:
        t = load_target(target)
    except TargetNotReady as e:
        raise Abort(str(e))
    status, body, delivery, elapsed = t.send(
        path.read_bytes(), event, delivery, secret="wrong-secret" if bad_signature else None)
    (ok if 200 <= status < 300 else warn)(f"{status} {body}  event={event} delivery={delivery} ({elapsed:.2f}s, {target})")


# ---------------------------------------------------------------- 메뉴

def menu():
    while True:
        target = config.get_target()
        print(f"\n  student-github-dashboard 개발 도구        현재 대상: {_c('1', target)}")
        print("  ─────────────────────────────────────────")
        print("   1) 환경 준비 (local: 전체 스택 기동 / aws: 초기 세팅)")
        print("   2) 상태 보기")
        print("   3) 테스트 실행 (unit + e2e)")
        print("   4) 샘플 이벤트 보내기")
        print(f"   5) 대상 전환 → {'aws' if target == 'local' else 'local'}")
        print("   6) 로컬 로그 보기")
        print("   7) 로컬 스택 종료")
        print("   8) M1 시연 점검 (명세 6-2)")
        print("   0) 나가기")
        choice = ask("번호")
        try:
            if choice == "1":
                cmd_up(target, argparse.Namespace(dev_api=False, dev_worker=False, yes=False, email=None))
            elif choice == "2":
                cmd_status(target)
            elif choice == "3":
                cmd_test(target)
            elif choice == "4":
                names = list_fixtures()
                for i, n in enumerate(names, 1):
                    print(f"     {i}) {n}")
                pick = ask("fixture 번호")
                if pick.isdigit() and 1 <= int(pick) <= len(names):
                    cmd_send(target, names[int(pick) - 1])
            elif choice == "5":
                cmd_use("aws" if target == "local" else "local")
            elif choice == "6":
                local.logs()
            elif choice == "7":
                local.down()
            elif choice == "8":
                check.m1(target)
            elif choice in ("0", "q", ""):
                return
        except Abort as e:
            fail(str(e))


# ---------------------------------------------------------------- 진입점

def build_parser():
    p = argparse.ArgumentParser(prog="sgd", add_help=False)
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("help")

    s = sub.add_parser("use"); s.add_argument("target", choices=config.TARGETS)
    s = sub.add_parser("up")
    s.add_argument("--target", choices=config.TARGETS)
    s.add_argument("--dev-api", action="store_true", help="api는 내 PC(8080)에서 실행")
    s.add_argument("--dev-worker", action="store_true", help="worker는 내 PC에서 실행")
    s.add_argument("--yes", action="store_true", help="aws: 적용 확인 생략 (금지 자원 검사는 유지)")
    s.add_argument("--email", help="aws: 알림 이메일")
    s = sub.add_parser("status"); s.add_argument("--target", choices=config.TARGETS)
    s = sub.add_parser("test")
    s.add_argument("kind", nargs="?", default="all", choices=("unit", "e2e", "all"))
    s.add_argument("--target", choices=config.TARGETS)
    s.add_argument("-k", help="pytest -k 필터")
    s = sub.add_parser("send")
    s.add_argument("fixture")
    s.add_argument("--target", choices=config.TARGETS)
    s.add_argument("--event")
    s.add_argument("--delivery")
    s.add_argument("--bad-signature", action="store_true")
    c = sub.add_parser("check")
    csub = c.add_subparsers(dest="check_cmd", required=True)
    s = csub.add_parser("m1")
    s.add_argument("--target", choices=config.TARGETS)
    s.add_argument("--installation", type=int, help="실제 설치 ID (시연 때 App 설치 후)")
    s.add_argument("--keep", action="store_true", help="aws: fixture로 만든 가짜 설치 행을 지우지 않음")
    s = sub.add_parser("down"); s.add_argument("-v", "--volumes", action="store_true")
    w = sub.add_parser("web")
    wsub = w.add_subparsers(dest="web_cmd", required=True)
    s = wsub.add_parser("deploy"); s.add_argument("dir", nargs="?"); s.add_argument("--target", choices=config.TARGETS)
    d = sub.add_parser("db")
    dsub = d.add_subparsers(dest="db_cmd", required=True)
    dsub.add_parser("contract"); dsub.add_parser("psql")
    s = dsub.add_parser("reset"); s.add_argument("--yes", action="store_true")
    s = sub.add_parser("logs"); s.add_argument("service", nargs="?"); s.add_argument("-f", "--follow", action="store_true")
    m = sub.add_parser("admin")
    msub = m.add_subparsers(dest="admin_cmd", required=True)
    s = msub.add_parser("add"); s.add_argument("login"); s.add_argument("--professor", action="store_true")
    s.add_argument("--target", choices=config.TARGETS)
    s = msub.add_parser("remove"); s.add_argument("login"); s.add_argument("--target", choices=config.TARGETS)
    s = msub.add_parser("delete"); s.add_argument("login"); s.add_argument("--yes", action="store_true")
    s.add_argument("--target", choices=config.TARGETS)
    s = msub.add_parser("list"); s.add_argument("--target", choices=config.TARGETS)
    s = msub.add_parser("bootstrap"); s.add_argument("username"); s.add_argument("--target", choices=config.TARGETS)
    s = msub.add_parser("reset"); s.add_argument("username"); s.add_argument("--target", choices=config.TARGETS)
    g = sub.add_parser("app")
    gsub = g.add_subparsers(dest="app_cmd", required=True)
    gsub.add_parser("list")
    s = gsub.add_parser("uninstall"); s.add_argument("installation_id", type=int); s.add_argument("--yes", action="store_true")

    a = sub.add_parser("aws")
    asub = a.add_subparsers(dest="aws_cmd", required=True)
    asub.add_parser("login")
    s = asub.add_parser("secret"); s.add_argument("name"); s.add_argument("file", nargs="?")
    s = asub.add_parser("show"); s.add_argument("name")
    s = asub.add_parser("deploy"); s.add_argument("--version"); s.add_argument("--yes", action="store_true")
    s = asub.add_parser("pause"); s.add_argument("--yes", action="store_true")
    asub.add_parser("resume")
    asub.add_parser("backup")
    s = asub.add_parser("close"); s.add_argument("--yes", action="store_true")
    s = asub.add_parser("open"); s.add_argument("--yes", action="store_true")
    s = asub.add_parser("restore"); s.add_argument("file", nargs="?"); s.add_argument("--check", action="store_true")
    s.add_argument("--yes", action="store_true")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    target = getattr(args, "target", None) or config.get_target()
    try:
        if args.cmd is None:
            menu()
        elif args.cmd == "help":
            print(__doc__)
        elif args.cmd == "use":
            cmd_use(args.target)
        elif args.cmd == "up":
            cmd_up(target, args)
        elif args.cmd == "status":
            cmd_status(target)
        elif args.cmd == "test":
            cmd_test(target, args.kind, ["-k", args.k] if args.k else None)
        elif args.cmd == "send":
            cmd_send(target, args.fixture, args.event, args.delivery, args.bad_signature)
        elif args.cmd == "check":
            check.m1(target, args.installation, args.keep)
        elif args.cmd == "down":
            local.down(args.volumes)
        elif args.cmd == "logs":
            local.logs(args.service, args.follow)
        elif args.cmd == "web":
            web.deploy(target, args.dir)
        elif args.cmd == "db":
            if args.db_cmd == "contract":
                db.contract()
            elif args.db_cmd == "reset":
                db.reset(args.yes)
            else:
                db.psql()
        elif args.cmd == "admin":
            try:
                t = load_target(target)
            except TargetNotReady as e:
                raise Abort(str(e))
            if args.admin_cmd == "add":
                admin.add(t, args.login, "PROFESSOR" if args.professor else "ADMIN")
            elif args.admin_cmd == "remove":
                admin.remove(t, args.login)
            elif args.admin_cmd == "delete":
                admin.delete(t, args.login, args.yes)
            elif args.admin_cmd == "bootstrap":
                admin.bootstrap(t, args.username)
            elif args.admin_cmd == "reset":
                admin.reset(t, args.username)
            else:
                admin.list_admins(t)
        elif args.cmd == "app":
            if args.app_cmd == "list":
                app.list_installations()
            else:
                app.uninstall(args.installation_id, args.yes)
        elif args.cmd == "aws":
            if args.aws_cmd == "login":
                aws.login()
            elif args.aws_cmd == "secret":
                aws.set_secret(args.name, args.file)
            elif args.aws_cmd == "show":
                aws.show_secret(args.name)
            elif args.aws_cmd == "deploy":
                aws.deploy(args.version, args.yes)
            elif args.aws_cmd == "pause":
                aws.pause(args.yes)
            elif args.aws_cmd == "resume":
                aws.resume()
            elif args.aws_cmd == "backup":
                aws.backup()
            elif args.aws_cmd == "close":
                aws.close(args.yes)
            elif args.aws_cmd == "open":
                aws.reopen(args.yes)
            elif args.aws_cmd == "restore":
                aws.restore(args.file, check_only=args.check, auto_yes=args.yes)
    except Abort as e:
        fail(str(e))
        return 1
    except KeyboardInterrupt:
        print()
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
