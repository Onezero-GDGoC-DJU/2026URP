"""AWS 초기 세팅과 관리. 여러 번 실행해도 안전하다(이미 된 단계는 건너뜀).

setup 순서: 자격증명 확인 → state 버킷 → tfvars → terraform init
  → (처음 한 번) 1단계 apply: cost, secrets, ingest → 비밀값 생성
  → 전체 plan → 금지 자원 검사(T15) → 확인 후 apply (network, data, app, web, 배포 번들)
"""

import configparser
import getpass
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
    else:
        warn("EC2: 없음 (app 모듈 apply 전)")
    try:
        db = _session().client("rds").describe_db_instances(DBInstanceIdentifier=config.PREFIX)["DBInstances"][0]
        (ok if db["DBInstanceStatus"] == "available" else warn)(f"RDS: {db['DBInstanceClass']} {db['DBInstanceStatus']}")
    except ClientError:
        db = None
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


def resume():
    """RDS를 켜고 EC2를 켠다. EC2는 부팅할 때 sgd-deploy.service가 컨테이너를 다시 올린다 (user_data)."""
    import urllib.error
    import urllib.request

    from .targets import TargetNotReady, aws_target

    title("AWS 재가동 (RDS, EC2 켜기)")
    identity()
    inst, db = _app_instance(), _db_instance()
    if not inst or not db:
        raise Abort("EC2 또는 RDS가 없음 → 'sgd up'(대상 aws)")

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

    try:
        edge = (aws_target().edge_url or "").rstrip("/")
    except TargetNotReady:
        edge = ""
    if not edge:
        warn("CloudFront 주소를 찾지 못해 api 확인을 건너뜀 → 'sgd status'")
        return
    info("api가 뜰 때까지 기다리는 중 (부팅 뒤 이미지 확인, compose up)")
    deadline = time.time() + 600
    while True:
        try:
            with urllib.request.urlopen(f"{edge}/api/version", timeout=40) as response:
                ok(f"api 응답: {response.read(200).decode('utf-8', 'replace').strip()}")
                break
        except (urllib.error.URLError, OSError):
            if time.time() >= deadline:
                raise Abort("EC2는 켜졌지만 api가 10분 안에 응답하지 않음 → Session Manager에서 'journalctl -u sgd-deploy'")
            time.sleep(10)
    info("끈 동안의 이벤트는 큐(4일 보관)에서 worker가 이어서 처리한다")
    info("4일 넘게 껐다면 관리자 화면의 'GitHub과 다시 맞추기'로 활동을 채우고, "
         "그동안 새로 설치한 팀은 'sgd app list'와 관리자 화면을 맞춰 본다")
