"""sgd aws close / open / backup: 순서와 중단 조건 (AWS, Terraform 호출은 가짜로 바꾼다. boto3 없이 돈다)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from sgd import aws  # noqa: E402
from sgd.util import Abort  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.tfvars = self.dir / "terraform.tfvars"
        self.tfvars.write_text('alert_email = "team@example.com"\napp_version = "v0.3.11"\n')
        self.calls = []
        self.patch(aws.config, "TF_DIR", self.dir)
        self.patch(aws, "identity", return_value={"Account": "1"})
        self.patch(aws, "tf_init", side_effect=lambda bucket: self.calls.append("init"))
        self.patch(aws, "plan_and_apply", side_effect=lambda auto_yes=False: self.calls.append(
            f"apply protection={aws._tfvar('rds_deletion_protection')} collect={aws._tfvar('collect_enabled')}"))

    def patch(self, target, name, *args, **kwargs):
        patcher = mock.patch.object(target, name, *args, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()


class TfvarTest(Base):
    def test_set_adds_then_replaces(self):
        aws._set_tfvar("collect_enabled", "false")
        self.assertEqual(aws._tfvar("collect_enabled"), "false")
        self.assertTrue(aws.is_closed())
        aws._set_tfvar("collect_enabled", "true")
        self.assertEqual(self.tfvars.read_text().count("collect_enabled"), 1)
        self.assertFalse(aws.is_closed())

    def test_other_values_are_kept(self):
        aws._set_tfvar("rds_deletion_protection", "false")
        self.assertEqual(aws._tfvar("alert_email"), "team@example.com")
        self.assertEqual(aws._tfvar("app_version"), "v0.3.11")

    def test_missing_key_means_open(self):
        self.assertIsNone(aws._tfvar("collect_enabled"))
        self.assertFalse(aws.is_closed())

    def test_comment_line_is_not_a_value(self):
        self.tfvars.write_text("# collect_enabled = false\n")
        self.assertFalse(aws.is_closed())


class CloseTest(Base):
    def setUp(self):
        super().setUp()
        self.patch(aws, "confirm", return_value=True)
        self.patch(aws, "_app_instance", return_value={"InstanceId": "i-1", "State": {"Name": "stopped"}})
        self.patch(aws, "_db_instance", return_value={"DBInstanceStatus": "stopped"})
        self.patch(aws, "resume", side_effect=lambda: self.calls.append("resume"))
        self.patch(aws, "run_on_app", side_effect=lambda commands, comment, timeout=300: self.calls.append("stop writers"))
        self.backup = self.patch(aws, "backup", side_effect=self.fake_backup)
        self.left = self.patch(aws, "billable_left", return_value={"EC2": 0, "RDS": 0})

    def fake_backup(self, check=True):
        self.calls.append(f"backup check={check}")
        return Path("db-20261112-000000.dump")

    def test_backs_up_before_anything_is_deleted(self):
        aws.close()
        self.assertEqual(self.calls, [
            "resume", "stop writers", "backup check=True", "init",
            "apply protection=false collect=None",
            "apply protection=false collect=false",
        ])
        self.assertTrue(aws.is_closed())

    def test_failed_backup_deletes_nothing(self):
        self.backup.side_effect = Abort("복원한 행 수가 백업할 때와 다름")
        with self.assertRaises(Abort):
            aws.close()
        self.assertEqual(self.calls, ["resume", "stop writers"])
        self.assertIsNone(aws._tfvar("collect_enabled"))
        self.assertIsNone(aws._tfvar("rds_deletion_protection"))

    def test_needs_confirmation(self):
        aws.confirm.return_value = False
        with self.assertRaises(Abort):
            aws.close()
        self.assertEqual(self.calls, [])

    def test_leftover_resources_are_reported(self):
        self.left.return_value = {"EC2": 0, "퍼블릭 IP(EIP)": 1}
        with self.assertRaises(Abort):
            aws.close()

    def test_already_closed(self):
        aws._set_tfvar("collect_enabled", "false")
        aws._app_instance.return_value = None
        aws._db_instance.return_value = None
        aws.close()
        self.assertEqual(self.calls, [])


class ReopenTest(Base):
    def setUp(self):
        super().setUp()
        aws._set_tfvar("collect_enabled", "false")
        aws._set_tfvar("rds_deletion_protection", "false")
        self.patch(aws, "confirm", return_value=True)
        self.patch(aws, "_wait_api", side_effect=lambda timeout: self.calls.append("wait api"))
        self.patch(aws, "restore", side_effect=lambda path, auto_yes=False: self.calls.append(f"restore {path.name}"))
        self.latest = self.patch(aws, "latest_backup", return_value=Path("db-20261112-000000.dump"))

    def test_creates_then_restores_latest_backup(self):
        aws.reopen()
        self.assertEqual(self.calls, ["init", "apply protection=true collect=true", "wait api",
                                      "restore db-20261112-000000.dump"])
        self.assertFalse(aws.is_closed())

    def test_without_backup_starts_empty(self):
        self.latest.return_value = None
        aws.reopen()
        self.assertEqual(self.calls, ["init", "apply protection=true collect=true", "wait api"])


class CountsTest(unittest.TestCase):
    def test_parse_counts_ignores_other_lines(self):
        lines = ["users=3", "worker_schema_migrations=10", "sha256=abc", "NOTICE: x", "bad name=1", ""]
        self.assertEqual(aws._parse_counts(lines), {"users": 3, "worker_schema_migrations": 10})


if __name__ == "__main__":
    unittest.main()
