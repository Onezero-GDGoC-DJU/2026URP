"""terraform plan JSON에서 과금 위험 자원을 찾는다 (명세 2-2 금지 목록, 13-5, 점검조건 T15)."""

FORBIDDEN_TYPES = {
    "aws_nat_gateway": "NAT Gateway (시간당 + 처리량 과금)",
    "aws_lb": "로드밸런서 (시간당 과금)",
    "aws_alb": "로드밸런서 (시간당 과금)",
    "aws_elb": "로드밸런서 (시간당 과금)",
    "aws_route53_zone": "Route 53 호스티드 존",
    "aws_route53_record": "Route 53 레코드",
    "aws_route53domains_registered_domain": "도메인 구매",
    "aws_secretsmanager_secret": "Secrets Manager (SSM Parameter Store 사용)",
    "aws_kms_key": "고객관리형 KMS 키 (aws/ssm 기본 키 사용)",
    "aws_rds_cluster": "Aurora",
    "aws_wafv2_web_acl": "WAF",
    "aws_waf_web_acl": "WAF",
    "aws_ebs_volume": "추가 EBS (루트 볼륨만 사용)",
}
MAX_COUNT = {"aws_instance": 1, "aws_db_instance": 1, "aws_eip": 1}
ALLOWED_INSTANCE_TYPES = {"t3.small", "t3.micro"}
ALLOWED_DB_CLASSES = {"db.t4g.micro", "db.t3.micro"}
MAX_ROOT_VOLUME_GB = 20


def _resources(module):
    yield from module.get("resources", [])
    for child in module.get("child_modules", []):
        yield from _resources(child)


def planned_resources(plan):
    return list(_resources(plan.get("planned_values", {}).get("root_module", {})))


def summarize(plan):
    counts = {"create": 0, "update": 0, "delete": 0, "replace": 0}
    for rc in plan.get("resource_changes", []):
        actions = rc["change"]["actions"]
        if actions == ["create"]:
            counts["create"] += 1
        elif actions == ["update"]:
            counts["update"] += 1
        elif actions == ["delete"]:
            counts["delete"] += 1
        elif set(actions) == {"create", "delete"}:
            counts["replace"] += 1
    return counts


def check(plan):
    """금지 사항 목록(문자열)을 돌려준다. 비어 있으면 통과."""
    problems = []
    resources = planned_resources(plan)
    by_type = {}
    for r in resources:
        by_type.setdefault(r["type"], []).append(r)
        values = r.get("values") or {}

        if r["type"] in FORBIDDEN_TYPES:
            problems.append(f"{r['address']}: {FORBIDDEN_TYPES[r['type']]}")
        if r["type"] == "aws_vpc_endpoint" and values.get("vpc_endpoint_type") == "Interface":
            problems.append(f"{r['address']}: Interface VPC Endpoint (시간당 과금)")
        if r["type"] == "aws_db_instance":
            if values.get("multi_az"):
                problems.append(f"{r['address']}: RDS Multi-AZ")
            cls = values.get("instance_class")
            if cls and cls not in ALLOWED_DB_CLASSES:
                problems.append(f"{r['address']}: DB 클래스 {cls} (허용: {', '.join(sorted(ALLOWED_DB_CLASSES))})")
        if r["type"] == "aws_instance":
            itype = values.get("instance_type")
            if itype and itype not in ALLOWED_INSTANCE_TYPES:
                problems.append(f"{r['address']}: 인스턴스 {itype} (허용: {', '.join(sorted(ALLOWED_INSTANCE_TYPES))})")
            for vol in values.get("root_block_device") or []:
                size = vol.get("volume_size")
                if size and size > MAX_ROOT_VOLUME_GB:
                    problems.append(f"{r['address']}: 루트 볼륨 {size}GB (최대 {MAX_ROOT_VOLUME_GB}GB)")

    for rtype, limit in MAX_COUNT.items():
        n = len(by_type.get(rtype, []))
        if n > limit:
            problems.append(f"{rtype} {n}개 (최대 {limit}개)")
    return problems
