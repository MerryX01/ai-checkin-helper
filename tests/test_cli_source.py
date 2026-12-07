"""CLI --source 参数解析与透传：定时任务来源标记链路的回归保障。"""
import argparse
import unittest
from unittest import mock

from signin import cli
from signin.core.models import CheckinResult, Status


class CliSourceTest(unittest.TestCase):
    def test_run_parses_source_and_defaults_to_manual(self):
        with mock.patch.object(cli, "cmd_run", return_value=0) as mocked:
            with mock.patch.object(cli.config, "load", return_value={}):
                cli.main(["run", "--source", "scheduled"])
        self.assertEqual(mocked.call_args[0][1].source, "scheduled")

        with mock.patch.object(cli, "cmd_run", return_value=0) as mocked:
            with mock.patch.object(cli.config, "load", return_value={}):
                cli.main(["run"])
        self.assertEqual(mocked.call_args[0][1].source, "manual")

    def test_cmd_run_passes_source_to_history(self):
        results = [CheckinResult("trae", Status.OK, "签到成功", credits=200)]
        args = argparse.Namespace(dry_run=False, only="", no_notify=True, source="scheduled")
        with mock.patch.object(cli, "run_all", return_value=results):
            with mock.patch.object(cli.history, "append") as appended:
                with mock.patch.object(cli.logging_setup, "setup"):
                    with mock.patch("builtins.print"):
                        cli.cmd_run({}, args)
        appended.assert_called_once_with(results, source="scheduled")

    def test_cmd_run_dry_run_does_not_write_history(self):
        args = argparse.Namespace(dry_run=True, only="", no_notify=True, source="scheduled")
        with mock.patch.object(cli, "run_all", return_value=[]):
            with mock.patch.object(cli.history, "append") as appended:
                with mock.patch.object(cli.logging_setup, "setup"):
                    with mock.patch("builtins.print"):
                        cli.cmd_run({}, args)
        appended.assert_not_called()


if __name__ == "__main__":
    unittest.main()
