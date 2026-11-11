"""AWS 초기 세팅과 관리. 여러 번 실행해도 안전하다(이미 된 단계는 건너뜀).

setup 순서: 자격증명 확인 → state 버킷 → tfvars → terraform init
  → (처음 한 번) 1단계 apply: cost, secrets, ingest → 비밀값 생성
  → 전체 plan → 금지 자원 검사(T15) → 확인 후 apply (network, data, app, web, 배포 번들)
"""

import configparser
import getpass
import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path

from . import config, plan_check
from .util import Abort, ask, confirm, fail, info, ok, run, title, warn

AWS_DIR = Path("/root/.aws")


def _session():
    import boto3

    return boto3.Session(region_name=config.REGION)


# ---------------------------------------------------------------- 자격증명

def login():
    title("AWS 자격증명 입력")
    info("IAM 사용자의 Access key를 입력한다 (루트 계정 키 금지). 값은 호스트의 ~/.aws에 저장된다.")
    key_id = ask("AWS Access Key ID")
    secret = getpass.getpass("  ? AWS Secret Access Key (입력이 보이지 않음): ").strip()
    if not key_id or not secret:
        raise Abort("입력이 비어 있음")

    AWS_DIR.mkdir(exist_ok=True)
    profile = os.environ.get("AWS_PROFILE") or "default"
    creds = configparser.ConfigParser()
    creds.read(AWS_DIR / "credentials")
    creds[profile] = {"aws_access_key_id": key_id, "aws_secret_access_key": secret}
    with open(AWS_DIR / "credentials", "w") as f:
        creds.write(f)

    cfg = configparser.ConfigParser()
    cfg.read(AWS_DIR / "config")
    section = "default" if profile == "default" else f"profile {profile}"
    cfg[section] = {**(dict(cfg[section]) if section in cfg else {}), "region": config.REGION}
    with open(AWS_DIR / "config", "w") as f:
        cfg.write(f)

    identity()


def identity():
    from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

    try:
        ident = _session().client("sts").get_caller_identity()
    except (NoCredentialsError, ClientError, BotoCoreError) as e:
        raise Abort(f"AWS 자격증명 확인 실패 ({e.__class__.__name__}) → 'sgd aws login'")
    if ident["Arn"].endswith(":root"):
        raise Abort("루트 계정 자격증명입니다. IAM 사용자 키로 바꾸세요 (명세 2-1).")
    ok(f"계정 {ident['Account']}  사용자 {ident['Arn'].split('/')[-1]}")
    return ident


# ---------------------------------------------------------------- state 버킷

def state_bucket_name(account_id):
    # 계정 ID를 붙여 전역 이름 충돌을 피하고, 팀원이 각자 계정에 올려도 겹치지 않게 한다.
    return f"{config.PREFIX}-tfstate-{account_id}"


def ensure_state_bucket(name):
    from botocore.exceptions import ClientError

    s3 = _session().client("s3")
    try:
        s3.head_bucket(Bucket=name)
        ok(f"state 버킷 있음: {name}")
        return
    except ClientError as e:
        if e.response["Error"]["Code"] not in ("404", "NoSuchBucket", "NotFound"):
            raise Abort(f"state 버킷 확인 실패: {e}")

    s3.create_bucket(Bucket=name, CreateBucketConfiguration={"LocationConstraint": config.REGION})
    s3.put_public_access_block(Bucket=name, PublicAccessBlockConfiguration={
        "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
    s3.put_bucket_versioning(Bucket=name, VersioningConfiguration={"Status": "Enabled"})
    s3.put_bucket_encryption(Bucket=name, ServerSideEncryptionConfiguration={
        "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]})
    s3.put_bucket_lifecycle_configuration(Bucket=name, LifecycleConfiguration={"Rules": [{
        "ID": "expire-old-state", "Status": "Enabled", "Filter": {},
        "NoncurrentVersionExpiration": {"NoncurrentDays": 30},
        "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7}}]})
    s3.put_bucket_tagging(Bucket=name, Tagging={"TagSet": [{"Key": "project", "Value": config.PREFIX}]})
    ok(f"state 버킷 생성: {name}")


# ---------------------------------------------------------------- tfvars

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def ensure_tfvars(email=None):
    path = config.TF_DIR / "terraform.tfvars"
    text = path.read_text() if path.exists() else ""
    m = re.search(r'^\s*alert_email\s*=\s*"([^"]+)"', text, re.M)
    if m and not email:
        ok(f"알림 이메일: {m.group(1)}")
        return
    email = email or ask("예산/알람을 받을 팀 공용 이메일")
    if not EMAIL_RE.match(email):
        raise Abort(f"이메일 형식이 아님: {email!r}")
    if m:
        text = re.sub(r'^\s*alert_email\s*=.*$', f'alert_email = "{email}"', text, flags=re.M)
    else:
        text = f'alert_email = "{email}"\n' + text
    path.write_text(text)
    ok(f"알림 이메일 저장: {email} (infra/envs/prod/terraform.tfvars, 커밋 안 됨)")


# ---------------------------------------------------------------- terraform

def tf(*args, capture=False, env=None):
    return run(["terraform", *args], cwd=config.TF_DIR, capture=capture, env=env)


def _tf_env():
    """SSM의 DB 비밀번호가 있으면 TF_VAR로 넘긴다 (data 모듈용, state 밖에서 주입)."""
    value = read_param("db-password")
    return {"TF_VAR_db_password": value} if value and value != config.PLACEHOLDER else {}


def tf_init(state_bucket):
    tf("init", "-reconfigure", "-input=false", f"-backend-config=bucket={state_bucket}", capture=True)
    ok("terraform init")


def plan_and_apply(auto_yes=False, targets=()):
    title("Terraform plan" + (f" (1단계: {', '.join(targets)})" if targets else ""))
    env = _tf_env()
    tf("plan", "-input=false", f"-out={config.TF_PLAN}", *[f"-target={t}" for t in targets], env=env)
    plan = json.loads(tf("show", "-json", str(config.TF_PLAN), capture=True).stdout)

    counts = plan_check.summarize(plan)
    info(f"추가 {counts['create']} / 변경 {counts['update']} / 교체 {counts['replace']} / 삭제 {counts['delete']}")

    title("과금 위험 자원 검사 (T15)")
    problems = plan_check.check(plan)
    if problems:
        for p in problems:
            fail(p)
        raise Abort("금지 자원이 plan에 있어 중단합니다 (명세 2-2).")
    ok("NAT, 로드밸런서, Route 53, 추가 EC2/RDS 등 없음")

    if not any(counts.values()):
        ok("변경 없음 (T13)")
        return False

    destructive = counts["delete"] + counts["replace"]
    if destructive:
        warn(f"삭제/교체되는 자원이 {destructive}개 있습니다. 위 plan을 확인하세요.")
    if not auto_yes and not confirm("이 plan을 적용할까요?", strong=bool(destructive)):
        raise Abort("적용 취소")

    title("Terraform apply")
    tf("apply", "-input=false", str(config.TF_PLAN), env=env)
    ok("apply 완료")
    return True


def tf_outputs():
    try:
        return {k: v["value"] for k, v in json.loads(tf("output", "-json", capture=True).stdout).items()}
    except Abort:
        return {}


# ---------------------------------------------------------------- 비밀값

def read_param(short):
    from botocore.exceptions import ClientError

    try:
        return _session().client("ssm").get_parameter(
            Name=config.ssm_name(short), WithDecryption=True)["Parameter"]["Value"]
    except ClientError:
        return None


def _param_ready(short):
    value = read_param(short)
    return bool(value) and value != config.PLACEHOLDER


def put_param(short, value):
    _session().client("ssm").put_parameter(
        Name=config.ssm_name(short), Value=value, Type="SecureString", Overwrite=True)


def ensure_secrets():
    """CHANGE_ME인 값 중 자동 생성 가능한 것은 생성한다. 값은 출력하지 않는다."""
    title("비밀값 (SSM Parameter Store)")
    pending = []
    for short in config.SSM_PARAMS:
        value = read_param(short)
        if value is None:
            warn(f"{short}: 파라미터 없음 (apply 전)")
        elif value != config.PLACEHOLDER:
            ok(f"{short}: 입력됨")
        elif short in config.GENERATED_SECRETS:
            put_param(short, secrets.token_hex(32))
            ok(f"{short}: 랜덤 생성")
        else:
            pending.append(short)
            warn(f"{short}: 미입력 → GitHub App 생성 후 'sgd aws secret {short}'")
    return pending


def set_secret(short, path=None):
    if short == "github-app-key":
        if not path:
            raise Abort(f"pem 파일을 {config.SECRETS_DROP_DIR.relative_to(config.REPO)}/ 에 넣고 경로를 지정하세요\n"
                        f"  예: sgd aws secret github-app-key .sgd/secrets/app.pem")
        file = (config.REPO / path) if not Path(path).is_absolute() else Path(path)
        pem = file.read_text()
        if "PRIVATE KEY-----" not in pem:
            raise Abort("PEM 형식이 아닙니다")
        put_param(short, pem)
        ok("github-app-key 저장")
        if confirm(f"{path} 파일을 삭제할까요? (권장)"):
            file.unlink()
            ok("로컬 pem 삭제")
    elif short in ("github-client-secret",) + config.GENERATED_SECRETS:
        value = getpass.getpass(f"  ? {short} 값 (입력이 보이지 않음, 비우면 랜덤 생성): ").strip()
        if not value:
            if short == "github-client-secret":
                raise Abort("client secret은 GitHub에서 받아야 합니다")
            value = secrets.token_hex(32)
        put_param(short, value)
        ok(f"{short} 저장")
    else:
        raise Abort(f"알 수 없는 비밀값: {short} (가능: {', '.join(config.SSM_PARAMS)})")


def show_secret(short):
    if short == "github":
        return show_github_urls()
    if short not in ("webhook-secret", "admin-token"):
        raise Abort("화면 출력은 github(주소), webhook-secret(GitHub App 입력용), admin-token(시연용)만 허용합니다")
    value = read_param(short)
    if not value or value == config.PLACEHOLDER:
        raise Abort("아직 생성되지 않음 → 'sgd up'")
    warn("필요한 곳에만 붙여넣고, 메신저/문서/스크린샷에 남기지 마세요.")
    print(value)


def show_github_urls():
    """GitHub App 설정 화면에 넣을 값 (비밀 아님)."""
    outputs = tf_outputs()
    urls = outputs.get("github_app_urls")
    title("GitHub App 설정값")
    if not urls:
        webhook = outputs.get("webhook_url")
        if not webhook:
            raise Abort("Terraform output이 없음 → 'sgd up'(대상 aws). state를 읽을 수 있는 사람(A)만 실행 가능")
        info(f"Webhook URL   {webhook}")
        warn("CloudFront(web)가 아직 없어 Callback/Setup URL은 미정 → 나중에 수정 (재승인 불필요)")
        return
    info(f"Homepage URL  {urls['homepage_url']}")
    info(f"Callback URL  {urls['callback_url']}")
    info(f"Setup URL     {urls['setup_url']}")
    info(f"Webhook URL   {urls['webhook_url']}")
    info("Webhook secret은 'sgd aws show webhook-secret'")


# ---------------------------------------------------------------- 전체 흐름

def setup(auto_yes=False, email=None):
    title("AWS 자격증명")
    ident = identity()
    bucket = state_bucket_name(ident["Account"])

    title("Terraform state 버킷")
    ensure_state_bucket(bucket)

    title("설정값")
    ensure_tfvars(email)

    title("Terraform init")
    tf_init(bucket)

    # RDS 비밀번호와 CloudFront 헤더 값은 SSM에 먼저 있어야 한다 → 처음에는 수신부까지만 만들고 비밀값을 생성한다.
    if not all(_param_ready(p) for p in config.PREREQ_SECRETS):
        info("처음 세팅: 수신부(cost, secrets, ingest)를 먼저 만들고 비밀값을 생성한 뒤 나머지를 만든다.")
        plan_and_apply(auto_yes, targets=config.PHASE1_MODULES)
        ensure_secrets()

    plan_and_apply(auto_yes)
    pending = ensure_secrets()

    outputs = tf_outputs()
    title("완료")
    urls = outputs.get("github_app_urls") or {}
    if outputs.get("webhook_url"):
        info(f"Webhook URL     {outputs['webhook_url']}")
        info("Webhook secret  'sgd aws show webhook-secret'로 확인 후 GitHub App에 입력")
    if outputs.get("web_url"):
        info(f"서비스 주소     {outputs['web_url']}")
        info(f"Callback URL    {urls.get('callback_url', '')}")
        info("EC2가 컨테이너를 띄우기까지 5~10분 걸린다. 확인: 'sgd status', 'sgd test e2e'")
    if pending:
        info(f"남은 수동 입력  {', '.join(pending)} (GitHub App 생성 후, docs/runbook/github-app.md)")
    info("SNS 구독 확인 메일의 'Confirm subscription'을 눌러야 알람이 옵니다.")


def status():
    title("AWS 상태")
    try:
        ident = identity()
    except Abort as e:
        fail(str(e))
        return
    from botocore.exceptions import ClientError

    bucket = state_bucket_name(ident["Account"])
    try:
        _session().client("s3").head_bucket(Bucket=bucket)
        ok(f"state 버킷: {bucket}")
    except ClientError:
        warn("state 버킷 없음 → 'sgd up'으로 초기 세팅")
        return

    from .targets import TargetNotReady, aws_target

    try:
        t = aws_target()
        ok(f"Webhook URL: {t.webhook_url}")
        ok(f"S3 raw: {t.raw_bucket}")
        ok(f"SQS: {t.queue_url}")
        (ok if t.edge_url else warn)(f"CloudFront: {t.edge_url or '아직 없음 (web 모듈 11/12)'}")
    except TargetNotReady as e:
        warn(str(e))
    inst = _app_instance()
    if inst:
        (ok if inst["State"]["Name"] == "running" else warn)(
            f"EC2: {inst['InstanceId']} {inst['InstanceType']} {inst['State']['Name']}")
    elif is_closed():
        info("EC2, 퍼블릭 IP, RDS: 없음 (닫힌 상태, collect_enabled = false) → 다시 열려면 'sgd aws open'")
    else:
        warn("EC2: 없음 (app 모듈 apply 전)")
    try:
        db = _session().client("rds").describe_db_instances(DBInstanceIdentifier=config.PREFIX)["DBInstances"][0]
        (ok if db["DBInstanceStatus"] == "available" else warn)(f"RDS: {db['DBInstanceClass']} {db['DBInstanceStatus']}")
    except ClientError:
        db = None
        if not is_closed():
            warn("RDS: 없음 (data 모듈 apply 전)")
    if (inst and inst["State"]["Name"] == "stopped") or (db and db["DBInstanceStatus"] == "stopped"):
        info("일시 중지 상태 → 다시 켜려면 'sgd aws resume'")
        if db and db.get("AutomaticRestartTime"):
            warn(f"RDS는 {_kst(db['AutomaticRestartTime'])}에 AWS가 자동으로 다시 켠다 → 그 뒤 'sgd aws pause'를 다시 실행")
    for short in config.SSM_PARAMS:
        v = read_param(short)
        state = "없음" if v is None else ("미입력" if v == config.PLACEHOLDER else "입력됨")
        (ok if state == "입력됨" else warn)(f"SSM {short}: {state}")


# ---------------------------------------------------------------- 배포 (EC2)

def _app_instance():
    ec2 = _session().client("ec2")
    res = ec2.describe_instances(Filters=[
        {"Name": "tag:Name", "Values": [f"{config.PREFIX}-app"]},
        {"Name": "instance-state-name", "Values": ["pending", "running", "stopping", "stopped"]},
    ])["Reservations"]
    instances = [i for r in res for i in r["Instances"]]
    return instances[0] if instances else None


VERSION_RE = re.compile(r"^v\d+\.\d+\.\d+$")


def set_app_version(version):
    if not VERSION_RE.match(version):
        raise Abort(f"버전 형식은 vMAJOR.MINOR.PATCH (예: v0.2.0): {version!r}")
    path = config.TF_DIR / "terraform.tfvars"
    text = path.read_text() if path.exists() else ""
    line = f'app_version = "{version}"'
    if re.search(r"^\s*app_version\s*=", text, re.M):
        text = re.sub(r"^\s*app_version\s*=.*$", line, text, flags=re.M)
    else:
        text = text.rstrip("\n") + "\n" + line + "\n"
    path.write_text(text)
    ok(f"terraform.tfvars: {line}")


def deploy(version=None, auto_yes=False):
    """EC2에서 sgd-deploy를 다시 실행한다 (번들/비밀값 다시 받기, 이미지 pull, compose up).
    version을 주면 tfvars의 app_version을 바꾸고 apply(app.env 갱신)한 뒤 배포한다 (T4)."""
    ident = identity()
    if version:
        set_app_version(version)
        tf_init(state_bucket_name(ident["Account"]))
        plan_and_apply(auto_yes)

    title("배포 실행 (EC2)")
    try:
        out = run_on_app(["/usr/local/bin/sgd-deploy"], comment="sgd aws deploy", timeout=900)
    except Abort as e:
        raise Abort(f"{e}\n  Session Manager로 접속해 'journalctl -u sgd-deploy' 확인")
    for line in out.splitlines():
        info(line)
    ok("배포 완료 → 'sgd test e2e'로 확인")


def run_on_app(commands, comment, timeout=300):
    """EC2에서 SSM Run Command(AWS-RunShellScript)로 실행하고 표준출력을 돌려준다. 실패하면 Abort.
    SSH 없이 동작한다 (EC2 역할의 SSM 에이전트 권한만 사용)."""
    inst = _app_instance()
    if inst and inst["State"]["Name"] in ("stopping", "stopped"):
        raise Abort("EC2가 꺼져 있음 (일시 중지) → 'sgd aws resume'")
    if not inst and is_closed():
        raise Abort("닫힌 상태라 EC2가 없음 → 'sgd aws open'")
    if not inst or inst["State"]["Name"] != "running":
        raise Abort("실행 중인 EC2가 없음 → 'sgd up'(대상 aws)")
    iid = inst["InstanceId"]
    ssm = _session().client("ssm")
    cmd = ssm.send_command(
        InstanceIds=[iid], DocumentName="AWS-RunShellScript",
        Comment=comment, TimeoutSeconds=timeout,
        Parameters={"commands": list(commands)},
    )["Command"]["CommandId"]
    deadline = time.time() + timeout + 30
    while time.time() < deadline:
        time.sleep(3)
        try:
            inv = ssm.get_command_invocation(CommandId=cmd, InstanceId=iid)
        except ssm.exceptions.InvocationDoesNotExist:
            continue
        if inv["Status"] in ("Pending", "InProgress", "Delayed"):
            continue
        if inv["Status"] != "Success":
            err = "\n".join((inv.get("StandardErrorContent") or "").splitlines()[-20:])
            raise Abort(f"EC2 명령 실패 ({inv['Status']}, {iid}): {comment}\n{err}")
        return inv.get("StandardOutputContent") or ""
    raise Abort(f"EC2 명령이 {timeout}초 안에 끝나지 않음: {comment}")


# RDS는 VPC 내부라 PC에서 직접 접속할 수 없다. EC2에서 일회용 psql 컨테이너로 조회한다.
# 접속 정보는 EC2의 app.env(DB_HOST 등)와 secrets/worker.env(DB_PASSWORD)를 그대로 쓰고, 화면에 출력하지 않는다.
_PSQL = (
    "docker run --rm -i --env-file /opt/sgd/app.env --env-file /opt/sgd/secrets/worker.env postgres:17-alpine "
    "sh -c 'PGPASSWORD=\"$DB_PASSWORD\" exec psql \"host=$DB_HOST port=$DB_PORT dbname=$DB_NAME "
    "user=$DB_USER sslmode=require\" -v ON_ERROR_STOP=1 -X -q -At -F \"|\"'"
)


def rds_query(sql):
    """SQL 결과를 [(문자열, ...)]로 돌려준다 (NULL은 ''). 값에 '|'나 줄바꿈이 없는 조회(숫자, 상태, 로그인)에만 쓴다.
    SQL은 base64로 넘겨 EC2 셸이 해석하지 않는다. 그래도 sql에 외부 입력을 그대로 넣지 말 것."""
    import base64

    encoded = base64.b64encode(sql.encode()).decode()
    out = run_on_app([f"echo {encoded} | base64 -d | {_PSQL}"], comment="sgd rds query", timeout=180)
    return [tuple(line.split("|")) for line in out.splitlines() if line.strip()]


# ---------------------------------------------------------------- 일시 중지와 재가동
#
# 켜 둔 시간만큼 과금되는 것은 EC2와 RDS뿐이다. 둘을 꺼도 수신(API Gateway → Lambda → S3 원본·SQS)과
# 화면(S3·CloudFront)은 그대로 동작한다. 지우는 것이 아니라서 데이터와 주소(EIP, RDS 주소)는 그대로다.
# 끈 동안에도 나오는 값: 퍼블릭 IP 1개, EC2·RDS 디스크.

def _kst(when):
    from datetime import timedelta, timezone

    return when.astimezone(timezone(timedelta(hours=9))).strftime("%m/%d %H:%M KST")


def _db_instance():
    from botocore.exceptions import ClientError

    try:
        return _session().client("rds").describe_db_instances(DBInstanceIdentifier=config.PREFIX)["DBInstances"][0]
    except ClientError:
        return None


def _wait_db(wanted, timeout=1800):
    """RDS 상태가 wanted 중 하나가 될 때까지 기다린다. 마지막 상태(dict)를 돌려준다."""
    deadline = time.time() + timeout
    while True:
        db = _db_instance()
        if db is None:
            raise Abort("RDS가 없음 (data 모듈 apply 전)")
        if db["DBInstanceStatus"] in wanted:
            return db
        if time.time() >= deadline:
            raise Abort(f"RDS가 {timeout}초 안에 {'/'.join(wanted)} 상태가 되지 않음 (지금 {db['DBInstanceStatus']})")
        time.sleep(15)


def pause(auto_yes=False):
    """EC2를 끄고 RDS를 끈다. 순서: EC2(worker가 먼저 멈춤) → RDS."""
    title("AWS 일시 중지 (EC2, RDS 끄기)")
    identity()
    inst, db = _app_instance(), _db_instance()
    if not inst and not db:
        raise Abort("끌 자원이 없음 (app, data 모듈 apply 전)")
    info("끄는 것: EC2(api, worker), RDS. 지우지 않으므로 'sgd aws resume'으로 그대로 다시 켠다")
    info("계속 동작: App 설치와 webhook 수신(원본은 S3에 90일, 큐에 4일), 안내 화면")
    info("끈 동안에도 나오는 값: 퍼블릭 IP 1개, 디스크")
    if not auto_yes and not confirm("EC2와 RDS를 끌까요?"):
        raise Abort("취소")

    if inst and inst["State"]["Name"] in ("pending", "running"):
        ec2 = _session().client("ec2")
        ec2.stop_instances(InstanceIds=[inst["InstanceId"]])
        ec2.get_waiter("instance_stopped").wait(InstanceIds=[inst["InstanceId"]],
                                                WaiterConfig={"Delay": 10, "MaxAttempts": 60})
    if inst:
        ok(f"EC2 {inst['InstanceId']}: stopped")

    if db:
        db = _wait_db(("available", "stopping", "stopped"))
        if db["DBInstanceStatus"] == "available":
            info("RDS 끄는 중 (5~10분)")
            _session().client("rds").stop_db_instance(DBInstanceIdentifier=config.PREFIX)
        db = _wait_db(("stopped",))
        ok("RDS: stopped")
        if db.get("AutomaticRestartTime"):
            warn(f"RDS는 {_kst(db['AutomaticRestartTime'])}에 AWS가 자동으로 다시 켠다 (최대 7일). "
                 f"계속 꺼 두려면 그 뒤 'sgd aws pause'를 다시 실행")


def _wait_api(timeout):
    """CloudFront 주소로 api가 응답할 때까지 기다린다. 주소를 못 찾으면 False."""
    import urllib.error
    import urllib.request

    from .targets import TargetNotReady, aws_target

    try:
        edge = (aws_target().edge_url or "").rstrip("/")
    except TargetNotReady:
        edge = ""
    if not edge:
        warn("CloudFront 주소를 찾지 못해 api 확인을 건너뜀 → 'sgd status'")
        return False
    info("api가 뜰 때까지 기다리는 중 (부팅 뒤 이미지 확인, compose up)")
    deadline = time.time() + timeout
    while True:
        try:
            with urllib.request.urlopen(f"{edge}/api/version", timeout=40) as response:
                ok(f"api 응답: {response.read(200).decode('utf-8', 'replace').strip()}")
                return True
        except (urllib.error.URLError, OSError):
            if time.time() >= deadline:
                raise Abort(f"api가 {timeout // 60}분 안에 응답하지 않음 → Session Manager에서 'journalctl -u sgd-deploy'")
            time.sleep(10)


def resume():
    """RDS를 켜고 EC2를 켠다. EC2는 부팅할 때 sgd-deploy.service가 컨테이너를 다시 올린다 (user_data)."""
    title("AWS 재가동 (RDS, EC2 켜기)")
    identity()
    inst, db = _app_instance(), _db_instance()
    if not inst or not db:
        raise Abort("EC2 또는 RDS가 없음 → " + ("'sgd aws open'" if is_closed() else "'sgd up'(대상 aws)"))

    db = _wait_db(("available", "starting", "stopped"))
    if db["DBInstanceStatus"] == "stopped":
        info("RDS 켜는 중 (5~10분)")
        _session().client("rds").start_db_instance(DBInstanceIdentifier=config.PREFIX)
    _wait_db(("available",))
    ok("RDS: available")

    ec2 = _session().client("ec2")
    waiting = {"Delay": 10, "MaxAttempts": 60}
    if inst["State"]["Name"] == "stopping":
        ec2.get_waiter("instance_stopped").wait(InstanceIds=[inst["InstanceId"]], WaiterConfig=waiting)
    if inst["State"]["Name"] in ("stopping", "stopped"):
        ec2.start_instances(InstanceIds=[inst["InstanceId"]])
    ec2.get_waiter("instance_running").wait(InstanceIds=[inst["InstanceId"]], WaiterConfig=waiting)
    ok(f"EC2 {inst['InstanceId']}: running")

    if not _wait_api(600):
        return
    info("끈 동안의 이벤트는 큐(4일 보관)에서 worker가 이어서 처리한다")
    info("4일 넘게 껐다면 관리자 화면의 'GitHub과 다시 맞추기'로 활동을 채우고, "
         "그동안 새로 설치한 팀은 'sgd app list'와 관리자 화면을 맞춰 본다")


# ---------------------------------------------------------------- 백업과 복원
#
# RDS는 VPC 안에 있어 PC에서 바로 접속할 수 없다. EC2에서 pg_dump를 뜨고, 원본 버킷의 backup/에 잠깐 올렸다가
# PC의 .sgd/backup/으로 내려받은 뒤 버킷에서는 지운다. EC2 역할에는 버킷 쓰기 권한이 없어서 올릴 때는
# 10분짜리 서명 URL을 쓴다. 덤프에는 가입 정보와 운영자 계정이 들어 있다 (.sgd/는 git에 올라가지 않는다).

BACKUP_DIR = config.STATE_DIR / "backup"
CHECK_DB = "sgd_restore_check"
_DUMP_ON_APP = "/tmp/sgd-backup.dump"

# EC2에서 일회용 postgres 컨테이너로 명령을 실행한다 (접속 정보는 _PSQL과 같다. 화면에 출력하지 않는다)
_PG = (
    "docker run --rm -i --env-file /opt/sgd/app.env --env-file /opt/sgd/secrets/worker.env postgres:17-alpine "
    "sh -c 'export PGPASSWORD=\"$DB_PASSWORD\" PGHOST=\"$DB_HOST\" PGPORT=\"$DB_PORT\" PGUSER=\"$DB_USER\" "
    "PGSSLMODE=require; %s'"
)

# 표마다 정확한 행 수 (통계값이 아니라 count(*))
_COUNTS_SQL = (
    "SELECT table_name || '=' || (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM %I', "
    "table_name), false, true, '')))[1]::text FROM information_schema.tables "
    "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name"
)


def _counts_command(database):
    import base64

    encoded = base64.b64encode(_COUNTS_SQL.encode()).decode()
    return f"echo {encoded} | base64 -d | " + _PG % f'psql -d "{database}" -v ON_ERROR_STOP=1 -X -q -At'


def _parse_counts(lines):
    counts = {}
    for line in lines:
        name, sep, value = line.strip().partition("=")
        if sep and value.isdigit() and name.replace("_", "").isalnum():
            counts[name] = int(value)
    return counts


def _raw_bucket():
    from .targets import TargetNotReady, aws_target

    try:
        return aws_target().raw_bucket
    except TargetNotReady as e:
        raise Abort(str(e))


def _s3():
    from botocore.config import Config

    return _session().client("s3", config=Config(signature_version="s3v4"))


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def latest_backup():
    files = sorted(BACKUP_DIR.glob("db-*.dump")) if BACKUP_DIR.exists() else []
    return files[-1] if files else None


def backup(check=True):
    """운영 DB 전체를 pg_dump(-Fc)로 떠서 .sgd/backup/에 내려받는다. EC2와 RDS가 켜져 있어야 한다.
    check=True면 내려받은 파일을 운영 RDS의 임시 DB에 복원해 행 수가 같은지 확인한다."""
    title("운영 DB 백업")
    identity()
    bucket, s3 = _raw_bucket(), _s3()
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    key = f"backup/db-{stamp}.dump"
    url = s3.generate_presigned_url("put_object", Params={"Bucket": bucket, "Key": key}, ExpiresIn=600)

    out = run_on_app([
        "set -eu",
        "umask 077",
        _PG % 'pg_dump -d "$DB_NAME" -Fc --no-owner --no-privileges' + f" > {_DUMP_ON_APP}",
        f"echo sha256=$(sha256sum {_DUMP_ON_APP} | cut -d' ' -f1)",
        "echo version=$(grep '^APP_VERSION=' /opt/sgd/app.env | cut -d= -f2)",
        _counts_command("$DB_NAME"),
        f"curl -sS -f -o /dev/null -X PUT -T {_DUMP_ON_APP} '{url}'",
        f"rm -f {_DUMP_ON_APP}",
    ], comment="sgd aws backup", timeout=900)
    lines = out.splitlines()
    facts = dict(line.split("=", 1) for line in lines if line.startswith(("sha256=", "version=")))
    counts = _parse_counts(line for line in lines if not line.startswith(("sha256=", "version=")))
    if not facts.get("sha256") or not counts:
        raise Abort("EC2에서 덤프 결과를 읽지 못함")

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    path = BACKUP_DIR / f"db-{stamp}.dump"
    try:
        s3.download_file(bucket, key, str(path))
    finally:
        s3.delete_object(Bucket=bucket, Key=key)   # 버킷에는 남기지 않는다
    if _sha256(path) != facts["sha256"]:
        path.unlink()
        raise Abort("내려받은 파일이 EC2의 덤프와 다름 (sha256 불일치). 다시 실행하세요")

    note = {"created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "file": path.name,
            "bytes": path.stat().st_size, "sha256": facts["sha256"], "app_version": facts.get("version", ""),
            "tables": counts, "restore_checked": False}
    note_path = path.with_suffix(".json")
    note_path.write_text(json.dumps(note, ensure_ascii=False, indent=2) + "\n")
    ok(f"백업: .sgd/backup/{path.name} ({path.stat().st_size:,}바이트, 표 {len(counts)}개, 행 {sum(counts.values()):,}개)")
    info("이 파일에는 가입 정보와 운영자 계정이 들어 있다. git이나 공유 폴더에 올리지 않는다")

    if check:
        restore(path, check_only=True)
    return path


def restore(path=None, check_only=False, auto_yes=False):
    """백업 파일을 운영 RDS에 복원한다.
    check_only=True: 임시 DB(sgd_restore_check)에 복원해 행 수만 비교하고 지운다. 운영 DB는 건드리지 않는다.
    check_only=False: api·worker를 멈추고 운영 DB에 덮어쓴 뒤 다시 올린다 (다시 열 때 쓴다)."""
    path = Path(path) if path else latest_backup()
    if path and not path.is_absolute():
        path = config.REPO / path
    if not path or not path.exists():
        raise Abort("백업 파일이 없음 → 'sgd aws backup' 또는 'sgd aws restore <파일>'")
    note_path = path.with_suffix(".json")
    note = json.loads(note_path.read_text()) if note_path.exists() else {}
    expected = note.get("tables") or {}
    if note.get("sha256") and _sha256(path) != note["sha256"]:
        raise Abort(f"{path.name}이 백업할 때와 다름 (sha256 불일치)")

    title("백업 복원 시험 (임시 DB)" if check_only else "운영 DB 복원")
    identity()
    if not check_only:
        warn(f"운영 DB의 내용을 {path.name}의 내용으로 바꾼다. 지금 DB에만 있는 데이터는 사라진다")
        if not auto_yes and not confirm("운영 DB에 복원할까요?", strong=True):
            raise Abort("취소")

    bucket, s3 = _raw_bucket(), _s3()
    key = f"backup/restore-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}.dump"
    s3.upload_file(str(path), bucket, key)
    fetch = [
        "set -eu",
        "umask 077",
        ". /etc/sgd/sgd.conf",
        f"aws s3 cp 's3://{bucket}/{key}' {_DUMP_ON_APP} --only-show-errors --region \"$AWS_REGION\"",
    ]
    if check_only:
        commands = fetch + [
            _PG % f"dropdb --if-exists {CHECK_DB} && createdb {CHECK_DB}",
            "rc=0",
            _PG % f"pg_restore --no-owner --no-privileges --single-transaction -d {CHECK_DB}" + f" < {_DUMP_ON_APP} || rc=$?",
            f"[ $rc -ne 0 ] || {{ {_counts_command(CHECK_DB)}; }} || rc=$?",
            _PG % f"dropdb --if-exists {CHECK_DB}",
            f"rm -f {_DUMP_ON_APP}",
            "exit $rc",
        ]
    else:
        compose = "docker compose -p sgd --env-file /opt/sgd/app.env -f /opt/sgd/compose.yml"
        commands = fetch + [
            f"{compose} stop api worker",
            "rc=0",
            _PG % 'pg_restore --clean --if-exists --no-owner --no-privileges --single-transaction -d "$DB_NAME"'
            + f" < {_DUMP_ON_APP} || rc=$?",
            f"[ $rc -ne 0 ] || {{ {_counts_command('$DB_NAME')}; }} || rc=$?",
            f"{compose} start api worker",
            f"rm -f {_DUMP_ON_APP}",
            "exit $rc",
        ]
    try:
        out = run_on_app(commands, comment="sgd aws restore" + (" --check" if check_only else ""), timeout=900)
    finally:
        s3.delete_object(Bucket=bucket, Key=key)

    counts = _parse_counts(out.splitlines())
    if not counts:
        raise Abort("복원한 DB의 행 수를 읽지 못함")
    if expected and counts != expected:
        diff = sorted(name for name in set(counts) | set(expected) if counts.get(name) != expected.get(name))
        raise Abort(f"복원한 행 수가 백업할 때와 다름: {', '.join(diff)}")
    ok(f"복원 확인: 표 {len(counts)}개, 행 {sum(counts.values()):,}개"
       + (" (백업할 때와 같음)" if expected else " (비교할 기록 없음)"))
    if check_only and note:
        note["restore_checked"] = True
        note_path.write_text(json.dumps(note, ensure_ascii=False, indent=2) + "\n")
    return counts


# ---------------------------------------------------------------- 닫기와 다시 열기
#
# 끄기(pause)로는 퍼블릭 IP와 디스크 값이 남고 RDS가 7일 뒤 다시 켜진다. 닫기(close)는 EC2, 퍼블릭 IP, RDS를
# Terraform으로 지운다 (tfvars의 collect_enabled = false). 수신, 화면, 네트워크, 비밀값, CloudFront 주소는 그대로다.
# DB는 지우기 전에 .sgd/backup/에 내려받고, 다시 열 때(open) 새 RDS에 복원한다.

_COMPOSE = "docker compose -p sgd --env-file /opt/sgd/app.env -f /opt/sgd/compose.yml"


def _tfvar(key):
    path = config.TF_DIR / "terraform.tfvars"
    text = path.read_text() if path.exists() else ""
    found = re.search(rf'^[ \t]*{re.escape(key)}[ \t]*=[ \t]*"?([^"\n#]*?)"?[ \t]*(#.*)?$', text, re.M)
    return found.group(1).strip() if found else None


def _set_tfvar(key, value):
    """value는 HCL 표기 그대로 넣는다 (true, false, "문자열")."""
    path = config.TF_DIR / "terraform.tfvars"
    text = path.read_text() if path.exists() else ""
    line = f"{key} = {value}"
    if re.search(rf"^[ \t]*{re.escape(key)}[ \t]*=", text, re.M):
        text = re.sub(rf"^[ \t]*{re.escape(key)}[ \t]*=.*$", line, text, flags=re.M)
    else:
        text = text.rstrip("\n") + "\n" + line + "\n"
    path.write_text(text)
    ok(f"terraform.tfvars: {line}")


def is_closed():
    return _tfvar("collect_enabled") == "false"


def billable_left():
    """켜 둔 시간이나 용량만큼 과금되는 자원이 남았는지 센다 (이 프로젝트가 만들 수 있는 종류만)."""
    session = _session()
    ec2, rds = session.client("ec2"), session.client("rds")
    instances = [i for r in ec2.describe_instances(Filters=[
        {"Name": "instance-state-name", "Values": ["pending", "running", "stopping", "stopped"]},
    ])["Reservations"] for i in r["Instances"]]
    return {
        "EC2": len(instances),
        "퍼블릭 IP(EIP)": len(ec2.describe_addresses()["Addresses"]),
        "디스크(EBS)": len(ec2.describe_volumes()["Volumes"]),
        "NAT": len([n for n in ec2.describe_nat_gateways()["NatGateways"] if n["State"] != "deleted"]),
        "RDS": len(rds.describe_db_instances()["DBInstances"]),
        "RDS 스냅샷": len(rds.describe_db_snapshots(SnapshotType="manual")["DBSnapshots"]),
        "RDS 자동 백업": len(rds.describe_db_instance_automated_backups()["DBInstanceAutomatedBackups"]),
    }


def close(auto_yes=False):
    """EC2, 퍼블릭 IP, RDS를 지운다.
    순서: 켜기 → api·worker 멈춤 → 백업과 복원 시험 → RDS 삭제 보호 해제(apply) → collect_enabled = false(apply) → 확인."""
    title("AWS 닫기 (EC2, 퍼블릭 IP, RDS 삭제)")
    ident = identity()
    if is_closed() and not _app_instance() and not _db_instance():
        ok("이미 닫혀 있음")
        return
    info("지우기 전에 DB를 .sgd/backup/에 내려받고, 복원이 되는지 시험한다")
    info("남는 것: 수신(API Gateway, Lambda, S3, SQS), 화면(S3, CloudFront 주소 그대로), 네트워크, 비밀값")
    info("다시 열기: 'sgd aws open' (새 RDS와 EC2를 만들고 백업을 복원한다. 20분쯤)")
    if not auto_yes and not confirm("백업한 뒤 EC2, 퍼블릭 IP, RDS를 지울까요?", strong=True):
        raise Abort("취소")

    resume()                                                    # 백업과 삭제 보호 해제에는 둘 다 켜져 있어야 한다
    run_on_app([f"{_COMPOSE} stop api worker"], comment="sgd aws close: stop api, worker")
    ok("api, worker 멈춤 (백업 뒤에 DB가 바뀌지 않게)")
    path = backup(check=True)                                   # 실패하면 여기서 멈춘다 (아무것도 지우지 않음)

    tf_init(state_bucket_name(ident["Account"]))
    _set_tfvar("rds_deletion_protection", "false")
    plan_and_apply(auto_yes)                                    # RDS 삭제 보호만 바뀐다
    deadline = time.time() + 180
    while (_db_instance() or {}).get("DeletionProtection"):     # 해제가 반영된 뒤에 지운다
        if time.time() >= deadline:
            raise Abort("RDS 삭제 보호가 아직 풀리지 않음 → 잠시 뒤 'sgd aws close'를 다시 실행")
        time.sleep(10)
    _set_tfvar("collect_enabled", "false")
    plan_and_apply(auto_yes)                                    # EC2, EIP, RDS 삭제 + CloudFront 수정

    title("남은 과금 자원")
    left = billable_left()
    for name, count in left.items():
        (ok if count == 0 else warn)(f"{name}: {count}")
    if any(left.values()):
        raise Abort("아직 남은 자원이 있음 → 위 목록을 확인하고 'sgd aws close'를 다시 실행")
    ok(f"닫힘. 백업: .sgd/backup/{path.name} (이 파일을 지우면 복원할 수 없다)")
    info("webhook 요청 수만큼 API Gateway와 S3 요금이 조금 나온다. 0으로 하려면 GitHub App 설정에서 Webhook의 Active를 끈다")


def reopen(auto_yes=False):
    """EC2, 퍼블릭 IP, RDS를 다시 만들고 가장 최근 백업을 복원한다."""
    title("AWS 다시 열기 (EC2, 퍼블릭 IP, RDS 생성)")
    ident = identity()
    path = latest_backup()
    if path:
        info(f"복원할 백업: .sgd/backup/{path.name}")
    else:
        warn("백업 파일이 없음 (.sgd/backup/) → 빈 DB로 시작한다")
    info("EC2, 퍼블릭 IP, RDS를 켜 두면 시간만큼 과금된다")
    if not auto_yes and not confirm("다시 열까요?"):
        raise Abort("취소")

    tf_init(state_bucket_name(ident["Account"]))
    _set_tfvar("collect_enabled", "true")
    _set_tfvar("rds_deletion_protection", "true")
    plan_and_apply(auto_yes)                                    # RDS 생성에 10분쯤 걸린다
    _wait_api(1200)                                             # 새 EC2: Docker 설치, 이미지 받기, DB 마이그레이션
    if path:
        restore(path, auto_yes=True)                            # 위에서 이미 확인을 받았다
    info("다음: GitHub App의 Webhook Active가 꺼져 있으면 켠다 → 'sgd test e2e'(대상 aws) → 관리자 화면 'GitHub과 다시 맞추기'")
