"""plan_check 단위 테스트 (T15 자동 검사가 실제로 막는지)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from sgd import plan_check  # noqa: E402


def plan(*resources, changes=()):
    return {
        "planned_values": {"root_module": {"child_modules": [{"resources": list(resources)}]}},
        "resource_changes": [{"change": {"actions": a}} for a in changes],
    }


def res(rtype, name="this", **values):
    return {"address": f"module.x.{rtype}.{name}", "type": rtype, "values": values}


class PlanCheckTest(unittest.TestCase):
    def test_current_ingest_resources_pass(self):
        p = plan(res("aws_s3_bucket"), res("aws_sqs_queue"), res("aws_lambda_function"),
                 res("aws_apigatewayv2_api"), res("aws_ssm_parameter"), res("aws_budgets_budget"))
        self.assertEqual(plan_check.check(p), [])

    def test_forbidden_types_are_blocked(self):
        for rtype in ("aws_nat_gateway", "aws_lb", "aws_route53_zone", "aws_secretsmanager_secret", "aws_kms_key"):
            with self.subTest(rtype=rtype):
                self.assertEqual(len(plan_check.check(plan(res(rtype)))), 1)

    def test_interface_endpoint_blocked_gateway_allowed(self):
        self.assertTrue(plan_check.check(plan(res("aws_vpc_endpoint", vpc_endpoint_type="Interface"))))
        self.assertFalse(plan_check.check(plan(res("aws_vpc_endpoint", vpc_endpoint_type="Gateway"))))

    def test_second_instance_and_db_blocked(self):
        p = plan(res("aws_instance", "a", instance_type="t3.small"), res("aws_instance", "b", instance_type="t3.small"))
        self.assertIn("aws_instance 2개 (최대 1개)", plan_check.check(p))
        p = plan(res("aws_db_instance", "a", instance_class="db.t4g.micro"), res("aws_db_instance", "b", instance_class="db.t4g.micro"))
        self.assertIn("aws_db_instance 2개 (최대 1개)", plan_check.check(p))

    def test_sizes_and_multi_az(self):
        self.assertTrue(plan_check.check(plan(res("aws_instance", instance_type="m5.large"))))
        self.assertTrue(plan_check.check(plan(res("aws_instance", instance_type="t3.small", root_block_device=[{"volume_size": 30}]))))
        self.assertTrue(plan_check.check(plan(res("aws_db_instance", instance_class="db.t4g.micro", multi_az=True))))
        self.assertFalse(plan_check.check(plan(res("aws_instance", instance_type="t3.small", root_block_device=[{"volume_size": 20}]))))

    def test_summary_counts(self):
        p = plan(changes=[["create"], ["create"], ["update"], ["delete", "create"], ["no-op"]])
        self.assertEqual(plan_check.summarize(p), {"create": 2, "update": 1, "delete": 0, "replace": 1})


if __name__ == "__main__":
    unittest.main()
