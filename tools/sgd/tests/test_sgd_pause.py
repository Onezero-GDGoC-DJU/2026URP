"""sgd aws pause / resume: 끄고 켜는 순서와 건너뛰기 (AWS 호출은 가짜로 바꾼다. boto3 없이 돈다)."""

import os
import sys
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from sgd import aws, targets  # noqa: E402
from sgd.util import Abort  # noqa: E402


class World:
    """EC2 한 대와 RDS 하나의 상태. 호출 순서를 calls에 남긴다."""

    def __init__(self, ec2, db):
        self.ec2 = ec2
        self.db = [db]      # 앞에서부터 하나씩 보여 주는 상태 (마지막 값은 계속 남는다)
        self.calls = []

    def client(self, name):
        return self

    # EC2
    def stop_instances(self, InstanceIds):
        self.calls.append("ec2.stop")
        self.ec2 = "stopped"

    def start_instances(self, InstanceIds):
        self.calls.append("ec2.start")
        self.ec2 = "running"

    def get_waiter(self, name):
        return SimpleNamespace(wait=lambda **kwargs: self.calls.append(f"wait.{name}"))

    # RDS
    def stop_db_instance(self, DBInstanceIdentifier):
        self.calls.append("rds.stop")
        self.db = ["stopping", "stopping", "stopped"]

    def start_db_instance(self, DBInstanceIdentifier):
        self.calls.append("rds.start")
        self.db = ["starting", "available"]

    def instance(self):
        return {"InstanceId": "i-1", "State": {"Name": self.ec2}}

    def database(self):
        status = self.db.pop(0) if len(self.db) > 1 else self.db[0]
        return {"DBInstanceStatus": status,
                "AutomaticRestartTime": datetime(2026, 11, 18, 17, 29, tzinfo=timezone.utc) if status == "stopped" else None}


class Response:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size=-1):
        return b'{"version":"v0.3.11"}'


class PauseResumeTest(unittest.TestCase):
    def use(self, world, confirm=True):
        for patcher in (
            mock.patch.object(aws, "_session", return_value=world),
            mock.patch.object(aws, "_app_instance", side_effect=world.instance),
            mock.patch.object(aws, "_db_instance", side_effect=world.database),
            mock.patch.object(aws, "identity", return_value={"Account": "1"}),
            mock.patch.object(aws, "confirm", return_value=confirm),
            mock.patch.object(aws.time, "sleep"),
            mock.patch.object(targets, "aws_target", return_value=SimpleNamespace(edge_url="https://edge.invalid/")),
            mock.patch("urllib.request.urlopen", return_value=Response()),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_pause_stops_ec2_then_rds(self):
        world = World("running", "available")
        self.use(world)
        aws.pause()
        self.assertEqual(world.calls, ["ec2.stop", "wait.instance_stopped", "rds.stop"])
        self.assertEqual(world.ec2, "stopped")

    def test_pause_skips_what_is_already_stopped(self):
        world = World("stopped", "stopped")
        self.use(world)
        aws.pause(auto_yes=True)
        self.assertEqual(world.calls, [])

    def test_pause_needs_confirmation(self):
        world = World("running", "available")
        self.use(world, confirm=False)
        with self.assertRaises(Abort):
            aws.pause()
        self.assertEqual(world.calls, [])

    def test_resume_starts_rds_then_ec2(self):
        world = World("stopped", "stopped")
        self.use(world)
        aws.resume()
        self.assertEqual(world.calls, ["rds.start", "ec2.start", "wait.instance_running"])

    def test_resume_when_already_running_changes_nothing(self):
        world = World("running", "available")
        self.use(world)
        aws.resume()
        self.assertEqual(world.calls, ["wait.instance_running"])

    def test_commands_on_ec2_point_to_resume_while_paused(self):
        world = World("stopped", "stopped")
        self.use(world)
        with self.assertRaises(Abort) as raised:
            aws.run_on_app(["true"], comment="test")
        self.assertIn("sgd aws resume", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
