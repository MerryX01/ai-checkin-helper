"""三平台的批量凭证抓取/只读验证回调（mock，不依赖真实客户端）。"""
import unittest
from unittest import mock

from signin import platforms
from signin.core.models import LoginState
from signin.platforms import qoder, trae, workbuddy


class Resp:
    def __init__(self, status=200, payload=None):
        self.status = status
        self.json = payload
        self.text = ""
        self.ok = 200 <= status < 300

    def snippet(self, n=160):
        return ""


class Client:
    def __init__(self, resp):
        self.resp = resp
        self.calls = []

    def get(self, url, headers=None, **kw):
        self.calls.append(("GET", url, headers))
        return self.resp

    def post(self, url, headers=None, **kw):
        self.calls.append(("POST", url, headers))
        return self.resp


class CaptureTest(unittest.TestCase):
    def test_trae_capture_enriches_account_id(self):
        state = LoginState(True, account="a", data={"token": "jwt", "device_id": "d"})
        with mock.patch.object(trae, "login_state", return_value=state):
            got = trae.capture_credential()
        self.assertTrue(got.ok)
        self.assertIn("device_id", got.data)

    def test_qoder_capture_delegates_login_state(self):
        state = LoginState(True, data={"token": "t"})
        with mock.patch.object(qoder, "login_state", return_value=state):
            self.assertEqual(qoder.capture_credential().data["token"], "t")

    def test_workbuddy_capture_keeps_token(self):
        state = LoginState(True, data={"token": "t", "uid": "u1"})
        with mock.patch.object(workbuddy, "login_state", return_value=state):
            got = workbuddy.capture_credential()
        self.assertEqual(got.data["token"], "t")
        self.assertEqual(got.data["uid"], "u1")

    def test_not_logged_in_returns_state_as_is(self):
        bad = LoginState(False, message="未登录")
        with mock.patch.object(trae, "login_state", return_value=bad):
            self.assertFalse(trae.capture_credential().ok)


class VerifyTest(unittest.TestCase):
    def test_qoder_verify_reads_campaigns_not_claim(self):
        client = Client(Resp(200, {"campaigns": []}))
        self.assertTrue(qoder.verify_credential(client, {"token": "t"}))
        self.assertEqual(client.calls[0][0], "GET")
        self.assertIn("/campaigns", client.calls[0][1])

    def test_qoder_verify_401_false(self):
        self.assertFalse(qoder.verify_credential(Client(Resp(401, {})), {"token": "t"}))

    def test_qoder_verify_no_token_false(self):
        self.assertFalse(qoder.verify_credential(Client(Resp(200, {})), {}))

    def test_trae_verify_reads_status(self):
        client = Client(Resp(200, {"code": 0, "checked_in": False}))
        self.assertTrue(trae.verify_credential(client, {"token": "t", "device_id": "d"}))
        self.assertIn("checkin_credits/status", client.calls[0][1])

    def test_workbuddy_verify_uses_activity_status(self):
        with mock.patch.object(workbuddy, "activity_status", return_value={"today_checked_in": False}):
            self.assertTrue(workbuddy.verify_credential(Client(Resp()), {"token": "t"}))
        with mock.patch.object(workbuddy, "activity_status", return_value=None):
            self.assertFalse(workbuddy.verify_credential(Client(Resp()), {"token": "t"}))

    def test_verify_exception_is_false(self):
        class Boom:
            def get(self, *a, **k):
                raise RuntimeError("net")
        self.assertFalse(qoder.verify_credential(Boom(), {"token": "t"}))


class SpecContractTest(unittest.TestCase):
    def test_batch_specs_wired(self):
        for key in ("trae", "qoder", "workbuddy"):
            spec = platforms.get(key)
            self.assertEqual(spec.batch_mode, "runner", key)
            self.assertTrue(callable(spec.capture_credential), key)
            self.assertTrue(callable(spec.verify_credential), key)

    def test_doubao_is_native(self):
        self.assertEqual(platforms.get("doubao").batch_mode, "native")

    def test_minimax_stays_single(self):
        self.assertEqual(platforms.get("minimax").batch_mode, "single")


if __name__ == "__main__":
    unittest.main()
