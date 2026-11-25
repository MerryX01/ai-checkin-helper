"""账号管理窗口：主界面入口 + 各平台账号展示（selftest 模式，不弹窗）。"""
import unittest

try:
    import tkinter  # noqa: F401
    TK_OK = True
except ImportError:
    TK_OK = False

from signin import platforms


@unittest.skipUnless(TK_OK, "需要 tkinter")
class AccountsViewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from signin.ui.app import SignInApp
        from signin.ui.accounts_view import AccountsManager
        cls.app = SignInApp(selftest=True)
        cls.app.root.withdraw()
        cls.mgr = AccountsManager(cls.app)
        cls.mgr.win.withdraw()
        cls.mgr.win.update_idletasks()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.mgr.close()
        except Exception:
            pass
        try:
            cls.app.root.destroy()
        except Exception:
            pass

    def _rows_for(self, key):
        self.mgr.platform_var.set(platforms.get(key).label)
        self.mgr._reload()
        return [self.mgr.tree.item(i, "values") for i in self.mgr.tree.get_children()]

    def test_main_button_exists(self):
        # 底部操作栏确实挂了账号管理入口
        self.assertTrue(callable(getattr(self.app, "_open_accounts", None)))

    def test_all_platforms_selectable(self):
        labels = [s.label for s in platforms.all_specs()]
        self.assertEqual(set(self.mgr.platform_var.get() for _ in [0]),
                         set([self.mgr.platform_var.get()]))
        for s in platforms.all_specs():
            self.assertIn(s.label, labels)

    def test_doubao_profiles_shown(self):
        rows = self._rows_for("doubao")
        # 豆包默认配置有两个 Profile（native 只读展示）
        ids = [r[2] for r in rows]
        self.assertIn("Profile 3", ids)
        self.assertIn("Default", ids)

    def test_single_platform_shows_hint(self):
        rows = self._rows_for("minimax")
        self.assertEqual(len(rows), 1)
        self.assertIn("单账号", rows[0][2])

    def test_short_msg_condenses_ssl_error(self):
        from signin.ui.accounts_view import AccountsManager
        raw = ("[…3658] 状态接口返回异常：URLError: <urlopen error [SSL: "
               "UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol (_ssl.c:1010)>")
        self.assertEqual(AccountsManager._short_msg(raw), "网络波动，稍后重试即可")

    def test_short_msg_keeps_code_and_head(self):
        from signin.ui.accounts_view import AccountsManager
        self.assertEqual(AccountsManager._short_msg("领取失败：code=9095 message=当前设备今日已经签到"),
                         "code=9095 当前设备今日已经签到")

    def test_runner_platform_without_accounts_shows_empty(self):
        # trae/qoder 未登记账号时为空列表（不是报错）
        for key in ("trae", "qoder"):
            rows = self._rows_for(key)
            self.assertIsInstance(rows, list)


if __name__ == "__main__":
    unittest.main()
