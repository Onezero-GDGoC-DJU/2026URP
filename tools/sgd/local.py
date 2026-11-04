"""로컬 Docker 스택 (compose/local/compose.yml)."""

from . import config
from .util import Abort, info, ok, run, title, wait_http_ok, warn

SERVICES = ("postgres", "moto", "ingest", "worker", "api", "caddy", "edge")


def _app_key():
    pem = config.LOCAL_GITHUB_DIR / "github-app-key.pem"
    return pem.read_text() if pem.exists() else config.PLACEHOLDER + "\n"


def compose(*args, env=None, check=True, capture=False):
    env = {"SGD_LOCAL_GITHUB_APP_KEY": _app_key(), **(env or {})}
    return run(["docker", "compose", "-f", str(config.LOCAL_COMPOSE), *args], env=env, check=check, capture=capture)


GITHUB_ENV_TEMPLATE = """\
# 개발용 GitHub App 값 (커밋 안 됨, sgd가 만든 파일). 비워 두면 GitHub 연동 기능만 꺼진 채로 동작한다.
# 운영 App과 따로 '개발용 App'을 만들어 쓰는 것을 권장 (docs/runbook/github-app.md).
# 값을 바꾼 뒤 'sgd up'을 다시 실행하면 반영된다.
GITHUB_APP_ID=
GITHUB_CLIENT_ID=
GITHUB_CLIENT_SECRET=
"""


def ensure_github_files():
    """compose가 참조하는 개발용 GitHub 파일이 없으면 빈 템플릿을 만든다 (.sgd/local/, 커밋 안 됨)."""
    d = config.LOCAL_GITHUB_DIR
    d.mkdir(parents=True, exist_ok=True)
    env = d / "github.env"
    if not env.exists():
        env.write_text(GITHUB_ENV_TEMPLATE)
    pem = d / "github-app-key.pem"
    if not pem.exists():
        pem.write_text(config.PLACEHOLDER + "\n")  # PEM이 아니면 worker는 App 연동을 끈 채로 동작해야 한다


def read_github_env():
    path = config.LOCAL_GITHUB_DIR / "github.env"
    values = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                values[k.strip()] = v.strip()
    return values


def up(dev_api=False, dev_worker=False):
    title("로컬 스택 기동 (AWS 대역 전체)")
    ensure_github_files()
    env = {
        "API_UPSTREAM": "host.docker.internal:8080" if dev_api else "api:8080",
    }
    services = [s for s in SERVICES if not (dev_api and s == "api") and not (dev_worker and s == "worker")]
    compose("up", "-d", "--build", "--remove-orphans", *services, env=env)
    for skipped, flag in (("api", dev_api), ("worker", dev_worker)):
        if flag:
            compose("rm", "-sf", skipped, check=False, capture=True)
            info(f"{skipped} 컨테이너 대신 내 PC에서 실행하는 {skipped}를 사용 (--dev-{skipped})")

    host = config.DOCKER_HOST_ALIAS
    p = config.LOCAL_PORTS
    if not wait_http_ok(f"http://{host}:{p['ingest']}/health", 90):
        raise Abort("ingest가 응답하지 않음 → 'sgd logs ingest'로 확인")
    ok("ingest(수신부) 준비됨")
    if wait_http_ok(f"http://{host}:{p['edge']}/api/health", 30):
        ok("edge → caddy → api 경로 준비됨")
    else:
        warn("edge → api 경로가 아직 응답하지 않음" + (" (내 PC의 api가 8080에서 실행 중인지 확인)" if dev_api else ""))
    print_endpoints()


def print_endpoints():
    p = config.LOCAL_PORTS
    title("로컬 주소 (AWS 대응)")
    info(f"웹/API (CloudFront)        http://localhost:{p['edge']}")
    info(f"Webhook (API Gateway)      http://localhost:{p['ingest']}/webhook")
    info(f"EC2 Caddy (직접 접근 시험)  http://localhost:{p['origin']}")
    info(f"S3·SQS·SSM (moto)          http://localhost:{p['moto']}")
    info(f"PostgreSQL (RDS)           localhost:{p['postgres']}  db/user=dashboard  pw={config.LOCAL_DB['password']}")


def down(volumes=False):
    title("로컬 스택 종료" + (" (DB 데이터 삭제)" if volumes else ""))
    compose("down", "--remove-orphans", *(["-v"] if volumes else []))
    ok("종료됨")


def status():
    title("로컬 스택 상태")
    result = compose("ps", "--format", "{{.Service}}\t{{.State}}\t{{.Status}}", capture=True, check=False)
    lines = [l for l in (result.stdout or "").splitlines() if l.strip()]
    if not lines:
        warn("실행 중인 컨테이너 없음 → 'sgd up'")
        return False
    for line in lines:
        svc, state, st = (line.split("\t") + ["", ""])[:3]
        (ok if state == "running" else warn)(f"{svc:<9} {st}")
    return True


def is_running():
    return wait_http_ok(f"http://{config.DOCKER_HOST_ALIAS}:{config.LOCAL_PORTS['ingest']}/health", 2)


def logs(service=None, follow=False):
    args = ["logs", "--tail", "100"] + (["-f"] if follow else []) + ([service] if service else [])
    compose(*args, check=False)
