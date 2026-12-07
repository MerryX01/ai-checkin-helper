"""界面：每行 4 列的平台卡片网格 + 每个平台独立的定时任务状态展示。"""
import time
import unittest

try:
    import tkinter
    TK_OK = True
except ImportError:  # pragma: no cover - 精简 Python 没有 tkinter
    TK_OK = False

from signin import platforms
from signin.services import settings
from signin.ui.theme import COLORS
from signin.ui.theme import COLORS


def _pump(app, seconds=0.35):
    end = time.time() + seconds
    while time.time() < end:
        app.root.update()
        time.sleep(0.02)


@unittest.skipUnless(TK_OK, "需要 tkinter")
class TaskGridTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from signin.ui import app as ui_app
        cls.app = ui_app.SignInApp()
        _pump(cls.app, 0.8)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.app.root.destroy()
        except Exception:
            pass

    def test_grid_layout_four_columns(self):
        specs = platforms.all_specs()
        self.assertEqual(len(self.app.panel_cards), len(specs))
        cols = [self.app.panel_cards[s.key]["card"].grid_info().get("column") for s in specs]
        self.assertEqual(cols, [i % 4 for i in range(len(specs))])
        rows = [self.app.panel_cards[s.key]["card"].grid_info().get("row") for s in specs]
        self.assertEqual(rows, [i // 4 for i in range(len(specs))])

    def test_card_has_schedule_widget(self):
        for key in platforms.keys():
            self.assertIn("sched", self.app.panel_cards[key])

    def test_unset_schedule_shows_placeholder(self):
        self.app._apply_task_states({k: settings.TaskInfo(registered=False) for k in platforms.keys()})
        _pump(self.app, 0.2)
        for key in platforms.keys():
            text = self.app.panel_cards[key]["sched"].cget("text")
            self.assertIn("未设置定时任务", text)

    def test_registered_schedule_shows_time(self):
        self.app._apply_task_states({
            "trae": settings.TaskInfo(registered=True, time_text="10:10", last_result="0"),
            "qoder": settings.TaskInfo(registered=False),
            "workbuddy": settings.TaskInfo(error="拒绝访问"),
            "doubao": settings.TaskInfo(registered=True, time_text="09:00"),
        })
        _pump(self.app, 0.2)
        self.assertIn("10:10", self.app.panel_cards["trae"]["sched"].cget("text"))
        # 颜色跟主题走，不写死色值（主题换过色也不需要改测试）
        self.assertEqual(self.app.panel_cards["trae"]["sched"].cget("fg"), COLORS["ok"])
        self.assertIn("未确认", self.app.panel_cards["workbuddy"]["sched"].cget("text"))
        self.assertEqual(self.app.panel_cards["workbuddy"]["sched"].cget("fg"), COLORS["err"])

    def test_dry_run_checkbox_removed(self):
        found = []

        def walk(w):
            for c in w.winfo_children():
                found.append(c)
                walk(c)

        walk(self.app.root)
        checks = [c for c in found if c.winfo_class() in ("TCheckbutton", "Checkbutton")]
        self.assertEqual(checks, [])

    def test_run_one_targets_single_platform(self):
        from unittest import mock
        self.app.form["enabled"]["trae"] = True
        with mock.patch.object(self.app, "_start_run") as sr:
            self.app._run_one("trae")
        sr.assert_called_once_with(False, only=["trae"])


if __name__ == '__main__':
    unittest.main()
