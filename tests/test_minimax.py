"""MiniMax Code：凭据读取、签到幂等、网关/时区与额度明细。"""
import base64
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from signin.core.models import Status
from signin.platforms import minimax
from tests.support import make_client


def panel(today_status=1, day_no=3, points=60, bonus=40):
    return {
        "scene": 1,
        "days": [
            {"day_no": 1, "points": 30, "bonus_points": 0, "status": 3, "is_today": False},
            {"day_no": day_no, "points": points, "bonus_points": bonus,
             "status": today_status, "is_today": True},
        ],
    }


def ok(data):
    return ("ok", 200, json.dumps({"base_resp": {"status_code": 0}, "data": data}).encode())


class CredentialTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name) / ".minimax"
        self.auth = self.data_dir / "auth"
        self.home = self.auth / "prod" / "cn" / "mcode-public"
        self.home.mkdir(parents=True)
        patcher = mock.patch.dict(os.environ, {"MINIMAX_DATA_DIR": str(self.data_dir)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _write_auth(self, token="at-1", generation=7, expires_in=3600, env="prod", region="cn"):
        # 按 MiniMax 约定独立算 account，校验实现里的 key 推导
        auth = self.data_dir / "auth"
        seed = f"{auth}\0mcode-public"
        account = base64.urlsafe_b64encode(hashlib.sha256(seed.encode()).digest()).decode().rstrip("=")
        key = f"com.minimax.mcode.oauth.{env}.{region}\0{account}"
        record = {
            "accessToken": token, "refreshToken": "rt-1", "tokenType": "Bearer",
            "expiresAtMs": int((__import__("time").time() + expires_in) * 1000),
            "generation": generation,
        }
        home = self.auth / env / region / "mcode-public"
        home.mkdir(parents=True, exist_ok=True)
        (home / "auth.json").write_text(
            json.dumps({"schemaVersion": 1, "records": {key: record}}), encoding="utf-8")
        return key

    def test_reads_token_and_region(self):
        self._write_auth(token="at-9")
        state = minimax.login_state()
        self.assertTrue(state.ok)
        self.assertEqual(state.data["token"], "at-9")
        self.assertEqual(state.data["region"], "cn")
        self.assertEqual(state.data["origin"], "https://agent.minimax.cn")

    def test_prefix_match_when_auth_home_moved(self):
        # 拷来的凭据 account 段对不上：按 service 前缀兜底，取 generation 最大的
        auth = self.data_dir / "auth"
        service = "com.minimax.mcode.oauth.prod.cn\0"
        records = {
            service + "old": {"accessToken": "at-old", "generation": 2, "expiresAtMs": 0},
            service + "new": {"accessToken": "at-new", "generation": 9, "expiresAtMs": 0},
        }
        (self.home / "auth.json").write_text(json.dumps({"records": records}), encoding="utf-8")
        state = minimax.login_state()
        self.assertTrue(state.ok)
        self.assertEqual(state.data["token"], "at-new")

    def test_expired_token_is_not_ok(self):
        self._write_auth(expires_in=-10)
        state = minimax.login_state()
        self.assertFalse(state.ok)
        self.assertIn("过期", state.message)

    def test_missing_auth_reports_path(self):
        state = minimax.login_state()
        self.assertFalse(state.ok)
        self.assertIn("MiniMax Code", state.message)

    def test_matrix_origin_by_region(self):
        self.assertEqual(minimax.matrix_origin("prod", "cn"), "https://agent.minimax.cn")
        self.assertEqual(minimax.matrix_origin("prod", "en"), "https://agent.minimax.io")
        self.assertEqual(minimax.matrix_origin("staging", "en"), "https://matrix-overseas-pre.xaminim.com")
        self.assertEqual(minimax.matrix_origin("prod", "xx"), "https://agent.minimax.cn")

    @mock.patch('signin.platforms.minimax.login_state',
                return_value=__import__('signin.core.models', fromlist=['LoginState']).LoginState(
                    False, message='未登录'))
    def test_check_requires_token_or_login(self, _login):
        self.assertTrue(minimax.check({}))
        self.assertEqual(minimax.check({'token': 'at-1'}), [])


class RunTest(unittest.TestCase):
    def setUp(self):
        self.section = {"token": "at-1"}

    def test_claim_success(self):
        client, calls = make_client([
            ok(panel(minimax.DAY_CLAIMABLE)),
            ok({"claim_result": 1, "points": 60, "claim_id": "c-1"}),
        ])
        res = minimax.run(client, self.section)
        self.assertEqual(res.status, Status.OK)
        self.assertEqual(res.credits, 60)
        self.assertEqual(calls[0][0], "GET")
        self.assertEqual(calls[1][0], "POST")
        self.assertIn("/signin/claim", calls[1][1])
        self.assertEqual(calls[0][2].get("Authorization"), "Bearer at-1")

    def test_already_claimed_does_not_post(self):
        client, calls = make_client([ok(panel(minimax.DAY_CLAIMED))])
        res = minimax.run(client, self.section)
        self.assertEqual(res.status, Status.ALREADY)
        self.assertEqual(res.credits, 100)
        self.assertEqual(len(calls), 1, "今日已领不应再发 claim")

    def test_claim_already_result_is_idempotent(self):
        client, _ = make_client([
            ok(panel(minimax.DAY_CLAIMABLE)),
            ok({"claim_result": 2, "points": 60}),
        ])
        res = minimax.run(client, self.section)
        self.assertEqual(res.status, Status.ALREADY)
        self.assertEqual(res.credits, 60)

    def test_upcoming_day_is_skipped(self):
        client, calls = make_client([ok(panel(minimax.DAY_UPCOMING))])
        res = minimax.run(client, self.section)
        self.assertEqual(res.status, Status.SKIPPED)
        self.assertEqual(len(calls), 1)

    def test_every_request_carries_timezone_id(self):
        client, calls = make_client([
            ok(panel(minimax.DAY_CLAIMABLE)),
            ok({"claim_result": 1, "points": 60}),
        ])
        minimax.run(client, self.section)
        for _, url, _headers, _data in calls:
            self.assertIn("timezone_id=Asia%2FShanghai", url)

    def test_custom_timezone(self):
        client, calls = make_client([ok(panel(minimax.DAY_CLAIMED))])
        minimax.run(client, {"token": "at-1", "timezone": "UTC"})
        self.assertIn("timezone_id=UTC", calls[0][1])

    def test_business_error_is_failed(self):
        body = {"base_resp": {"status_code": 1234, "status_msg": "活动结束"}, "data": {}}
        client, calls = make_client([("ok", 200, json.dumps(body).encode())])
        res = minimax.run(client, self.section)
        self.assertEqual(res.status, Status.FAILED)
        self.assertIn("活动结束", res.message)
        self.assertEqual(len(calls), 1)

    def test_expired_token_needs_setup(self):
        client, _ = make_client([("ok", 401, b"{}")])
        res = minimax.run(client, self.section)
        self.assertEqual(res.status, Status.NEED_SETUP)
        self.assertIn("401", res.message)

    def test_no_token_needs_setup(self):
        with mock.patch('signin.platforms.minimax.login_state',
                        return_value=__import__('signin.core.models', fromlist=['LoginState']).LoginState(
                            False, message='未登录')):
            res = minimax.run(None, {})
        self.assertEqual(res.status, Status.NEED_SETUP)

    def test_dry_run_sends_nothing(self):
        client, calls = make_client([("ok", 200, b"{}")])
        res = minimax.run(client, self.section, dry_run=True)
        self.assertEqual(res.status, Status.SKIPPED)
        self.assertEqual(calls, [])
        self.assertIn("dry-run", res.message)


class QuotaTest(unittest.TestCase):
    def test_reads_details_without_data_wrapper(self):
        # credit/details 响应直接是 {details:[...]}，没有 data 包层
        body = {"details": [
            {"credit_type": 1, "granted_amount": 100, "remaining_amount": 60,
             "consumed_amount": 40, "expire_at_ms": 1790000000000},
            {"credit_type": 2, "granted_amount": 30, "remaining_amount": 30,
             "consumed_amount": 0, "expire_at_ms": 0},
        ]}
        client, calls = make_client([("ok", 200, json.dumps(body).encode())])
        snap = minimax.quota(client, {"token": "at-1"})
        self.assertEqual(snap.status, Status.OK)
        self.assertEqual(snap.balance, 90)
        self.assertEqual(snap.total, 130)
        self.assertEqual(snap.used, 40)
        self.assertEqual(len(snap.details), 2)
        self.assertEqual(calls[0][0], "GET")
        self.assertIn("/credit/details", calls[0][1])

    def test_nested_details_also_supported(self):
        body = {"data": {"details": [{"credit_type": 1, "granted_amount": 10,
                                      "remaining_amount": 5, "consumed_amount": 5}]}}
        client, _ = make_client([("ok", 200, json.dumps(body).encode())])
        snap = minimax.quota(client, {"token": "at-1"})
        self.assertEqual(snap.balance, 5)

    def test_expired_login_needs_setup(self):
        client, _ = make_client([("ok", 403, b"{}")])
        snap = minimax.quota(client, {"token": "at-1"})
        self.assertEqual(snap.status, Status.NEED_SETUP)


if __name__ == "__main__":
    unittest.main()
