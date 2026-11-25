"""凭证快照库：加密落盘、跨账号隔离、明文不泄露。"""
import json
import tempfile
import unittest
from pathlib import Path

from signin.core import accounts as store


class VaultTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "accounts" / "vault.json"
        self.addCleanup(self.tmp.cleanup)

    def test_save_load_roundtrip(self):
        cred = {"token": "secret-token-123", "device_id": "d1", "uid": "abc"}
        store.save_credential("trae", "client:trae:1", cred, self.path)
        got = store.load_credential("trae", "client:trae:1", self.path)
        self.assertEqual(got, cred)

    def test_plaintext_never_written(self):
        store.save_credential("qoder", "client:qoder:1",
                              {"token": "SUPERSECRET_abc123"}, self.path)
        text = self.path.read_text(encoding="utf-8")
        self.assertNotIn("SUPERSECRET_abc123", text)
        self.assertNotIn("token", json.loads(text)["qoder"]["client:qoder:1"])

    def test_accounts_isolated_by_platform_and_id(self):
        store.save_credential("trae", "a1", {"token": "T1"}, self.path)
        store.save_credential("trae", "a2", {"token": "T2"}, self.path)
        store.save_credential("qoder", "a1", {"token": "Q1"}, self.path)
        self.assertEqual(store.load_credential("trae", "a1", self.path)["token"], "T1")
        self.assertEqual(store.load_credential("trae", "a2", self.path)["token"], "T2")
        self.assertEqual(store.load_credential("qoder", "a1", self.path)["token"], "Q1")
        self.assertEqual(set(store.stored_ids("trae", self.path)), {"a1", "a2"})

    def test_delete_and_missing(self):
        self.assertIsNone(store.load_credential("trae", "nope", self.path))
        store.save_credential("trae", "a1", {"token": "T1"}, self.path)
        store.delete_credential("trae", "a1", self.path)
        self.assertIsNone(store.load_credential("trae", "a1", self.path))
        self.assertEqual(store.stored_ids("trae", self.path), [])

    def test_new_id_stable_for_same_seed(self):
        a = store.new_id("trae", seed="user-123")
        b = store.new_id("trae", seed="user-123")
        c = store.new_id("trae", seed="user-456")
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        self.assertTrue(a.startswith("client:trae:"))

    def test_corrupt_vault_returns_none(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("{bad json", encoding="utf-8")
        self.assertIsNone(store.load_credential("trae", "a1", self.path))


class MergeAggregateTest(unittest.TestCase):
    def test_merge_section_overrides_credentials_keeps_common(self):
        merged = store.merge_section(
            {"base_url": "https://x", "token": "old", "enabled": True},
            {"token": "new", "device_id": "d1", "_internal": "drop"},
        )
        self.assertEqual(merged["base_url"], "https://x")
        self.assertEqual(merged["token"], "new")
        self.assertEqual(merged["device_id"], "d1")
        self.assertNotIn("_internal", merged)

    def test_aggregate_sums_credits_and_names_failures(self):
        from signin.core.models import CheckinResult, Status
        pairs = [
            ("主号", CheckinResult("trae", Status.OK, "签到成功", 100)),
            ("小号", CheckinResult("trae", Status.FAILED, "网络错误")),
        ]
        agg = store.aggregate(pairs, "trae")
        self.assertEqual(agg.status, Status.FAILED)
        self.assertEqual(agg.credits, 100)
        self.assertIn("主号", agg.message)
        self.assertIn("小号", agg.message)
        self.assertTrue(agg.detail["batch"])


if __name__ == "__main__":
    unittest.main()
