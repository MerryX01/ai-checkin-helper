"""签到历史：给额度看板补「今天已经签到到账多少」，不跨进程丢失。"""
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from signin.core.models import CheckinResult, Status
from signin.services import history


class HistoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "history.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def test_append_and_read_latest_today(self):
        history.append([CheckinResult("qoder", Status.OK, "领到了", credits=100)],
                       when=datetime(2026, 11, 16, 9, 0), path=self.path)
        history.append([CheckinResult("qoder", Status.ALREADY, "今天已领", credits=100)],
                       when=datetime(2026, 11, 16, 10, 30), path=self.path)
        got = history.today_results(path=self.path, today=date(2026, 11, 16))
        self.assertEqual(got["qoder"].status, Status.ALREADY)
        self.assertEqual(got["qoder"].credits, 100)

    def test_old_records_are_filtered(self):
        history.append([CheckinResult("trae", Status.OK, "昨天", credits=100)],
                       when=datetime(2026, 11, 15, 10, 0), path=self.path)
        got = history.today_results(path=self.path, today=date(2026, 11, 16))
        self.assertEqual(got, {})

    def test_broken_line_does_not_break_reading(self):
        self.path.write_text('{"date":"2026-11-16","platform":"x","status":"ok","credits":1}\nnot json\n',
                            encoding="utf-8")
        got = history.today_results(path=self.path, today=date(2026, 11, 16))
        self.assertIn("x", got)
        self.assertEqual(got["x"].credits, 1)

    def test_native_batch_detail_survives_roundtrip(self):
        """豆包 native：聚合结果的 detail.accounts 要落盘并能读回（账号管理显示每人状态）。"""
        r = CheckinResult(
            "doubao", Status.ALREADY, "秋心：已签 ｜ merryx：已签",
            credits=400,
            detail={"batch": True, "accounts": {
                "秋心": {"status": "already", "message": "秋心：今日已签 200"},
                "merryx": {"status": "already", "message": "merryx：今日已签 200"},
            }},
        )
        history.append([r], when=datetime(2026, 11, 23, 9, 0), path=self.path)
        got = history.today_results(path=self.path, today=date(2026, 11, 23))
        accounts = got["doubao"].detail.get("accounts") or {}
        self.assertEqual(set(accounts), {"秋心", "merryx"})
        self.assertEqual(accounts["秋心"]["status"], "already")

    def test_runner_account_rows_keep_account_field(self):
        """runner：多条账号结果各自落盘 account 字段。"""
        rows = [
            CheckinResult("trae", Status.OK, "A", credits=100, account="a1", account_label="A号"),
            CheckinResult("trae", Status.FAILED, "B", account="a2", account_label="B号"),
        ]
        history.append(rows, when=datetime(2026, 11, 23, 9, 0), path=self.path)
        got = history.today_results(path=self.path, today=date(2026, 11, 23))
        self.assertEqual(got["trae"].status, Status.FAILED)  # 聚合：任一失败即失败（对齐豆包）
        accounts = got["trae"].detail.get("accounts") or {}
        self.assertIn("A号", accounts)
        self.assertIn("B号", accounts)

    def test_write_keeps_one_line_per_result(self):
        history.append([
            CheckinResult("qoder", Status.OK, "q", credits=100),
            CheckinResult("trae", Status.ALREADY, "t", credits=200),
        ], when=datetime(2026, 11, 16, 11, 0), path=self.path)
        lines = self.path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[1])["platform"], "trae")

    def test_append_writes_source_and_defaults_to_manual(self):
        history.append([CheckinResult("doubao", Status.SKIPPED, "跳过")],
                       when=datetime(2026, 11, 18, 10, 0), path=self.path,
                       source="scheduled")
        history.append([CheckinResult("trae", Status.OK, "手动", credits=100)],
                       when=datetime(2026, 11, 18, 11, 0), path=self.path)
        rows = [json.loads(x) for x in self.path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(rows[0]["source"], "scheduled")
        self.assertEqual(rows[1]["source"], "manual")


class LoadRecordsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "history.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def _seed(self):
        # 三天、四个来源状态混合；含一条旧记录（无 source）和一条坏行
        self.path.write_text("\n".join([
            json.dumps({"at": "2026-11-16 10:00:00", "date": "2026-11-16", "platform": "trae",
                        "status": "ok", "credits": 200, "message": "旧记录"}),
            json.dumps({"at": "2026-11-18 10:10:19", "date": "2026-11-18", "platform": "doubao",
                        "status": "skipped", "credits": None, "message": "平台未到账，" * 20,
                        "source": "scheduled"}),
            "not json",
            json.dumps({"at": "2026-11-18 09:00:00", "date": "2026-11-18", "platform": "qoder",
                        "status": "already", "credits": 100, "message": "已领",
                        "source": "manual"}),
        ]), encoding="utf-8")

    def test_load_records_sorted_desc_and_tolerates_broken(self):
        self._seed()
        rows = history.load_records(path=self.path)
        self.assertEqual(len(rows), 3)  # 坏行跳过
        self.assertEqual(rows[0]["platform"], "doubao")
        self.assertEqual(rows[0]["at"], "2026-11-18 10:10:19")
        self.assertEqual(rows[-1]["source"], "legacy")  # 旧记录补 legacy
        # message 不截断，界面自己决定摘要
        self.assertGreater(len(rows[0]["message"]), 40)

    def test_load_records_filters_by_source(self):
        self._seed()
        self.assertEqual(len(history.load_records(path=self.path, source="scheduled")), 1)
        self.assertEqual(len(history.load_records(path=self.path, source="manual")), 1)
        self.assertEqual(len(history.load_records(path=self.path, source="legacy")), 1)

    def test_load_records_filters_by_days_relative_to_today(self):
        history.append([CheckinResult("trae", Status.OK, "x", credits=1)],
                       when=datetime.now(), path=self.path)
        history.append([CheckinResult("trae", Status.OK, "old", credits=1)],
                       when=datetime.now() - timedelta(days=30), path=self.path)
        self.assertEqual(len(history.load_records(days=7, path=self.path)), 1)
        self.assertEqual(len(history.load_records(path=self.path)), 2)

    def test_load_records_missing_file_returns_empty(self):
        self.assertEqual(history.load_records(path=self.path), [])


if __name__ == "__main__":
    unittest.main()
