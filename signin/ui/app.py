"""tkinter 界面。

面板完全由平台注册表生成：注册一个新平台，界面自动多出一张卡片和一个设置面板，
这里不需要任何改动。
"""
import os
import queue
import random
import subprocess
import sys
import threading
import time
import traceback
import tkinter as tk
import webbrowser
from datetime import date
from tkinter import filedialog, messagebox, ttk

from .. import VERSION, apps, gui as gui_mod, platforms
from ..core import config
from ..core.models import STATUS_CN, LoginState, Status
from ..services import history, runner, settings
from . import fx, theme

# 历史兼容：quota.py 等模块从 app.COLORS 取色；统一改走 theme.COLORS
COLORS = theme.COLORS

TITLE_PREFIX = "每日自动签到"


def _enable_dpi_awareness() -> None:
    """让窗口按真实像素绘制，否则 200% 缩放下控件会被裁切。"""
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
    except Exception:
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class SignInApp:
    def __init__(self, selftest: bool = False):
        self._selftest = bool(selftest)
        self.root = tk.Tk()
        self.root.title(TITLE_PREFIX + " · " + " / ".join(spec.label for spec in platforms.all_specs()))
        self.root.configure(bg=COLORS["bg"])

        self.scale = max(1.0, self.root.winfo_fpixels("1i") / 96.0)
        self._setup_geometry()
        self.fx = fx.FxEngine(self.root)
        self._setup_styles()

        self.path = str(config.ROOT / config.CONFIG_NAME)
        self.cfg = config.load(self.path)
        self.form = settings.form_from_config(self.cfg)
        self.vars: dict[str, dict] = {}
        self.panel_cards: dict[str, dict] = {}
        # 当天真实结果（含定时任务写的历史）：打开界面进度就是真的，不等手动跑一次
        self.results: dict[str, object] = history.today_results()
        self._results_day = date.today()
        self._last_sync = 0.0
        self._last_recheck = 0.0
        self._recheck_busy = False
        self.login_cache: dict[str, object] = {}
        self.show_advanced = False
        self.queue: queue.Queue = queue.Queue()
        self.current = platforms.all_specs()[0].key if platforms.all_specs() else ""
        self.running = False
        self.quota_window = None
        self.accounts_window = None
        self.time_var = tk.StringVar(value=(self.cfg.get("ui") or {}).get("time", settings.DEFAULT_TIME))
        self.status_var = tk.StringVar(value="")
        self.task_infos: dict = {}
        self.task_info = None

        for spec in platforms.all_specs():
            self.vars[spec.key] = {}
            for fld in spec.fields:
                self.vars[spec.key][fld.key] = (
                    tk.BooleanVar(value=bool(self.form[spec.key][fld.key]))
                    if fld.kind == "bool"
                    else tk.StringVar(value=str(self.form[spec.key][fld.key]))
                )

        self._build_backdrop()
        self._build_layout()
        self._load_timeline()  # 启动即从磁盘加载执行记录，打开应用即可见
        self._refresh_cards()
        self.root.bind("<FocusIn>", self._sync_today_results)
        self.root.bind("<Configure>", self._on_root_configure)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        # 牛皮纸风格：不做渐显、错峰点亮、前景动效，窗口直接以最终状态出现
        # 定时任务真实状态：启动就查一次，开界面即知道每个平台挂没挂
        self._refresh_task_state()
        # 常驻队列轮询：任务状态查询独立于签到，不能只在 running 时才消费
        self._poll()
        # 读屏类/UIA 客户端持续轮询可见窗口会吃掉半个核（fx.disable_uia_for 注释有实测），
        # 默认谢绝；确需读屏在 config.json 设 "ui": {"accessible": true}
        if not (self.cfg.get("ui") or {}).get("accessible", False):
            fx.disable_uia_for(self.root)
        # 自检只是在后台校验布局，不置顶、不抢焦点、不写「窗口已打开」日志
        if not self._selftest:
            self._bring_to_front()
            self._write_launch_mark()

    # ------------------------------------------------------------ 基础
    def P(self, value) -> int:
        return int(round(value * self.scale))

    def font(self, size_pt: int, bold: bool = False):
        px = int(round(size_pt * self.scale * 96 / 72))
        return ("Microsoft YaHei UI", -px, "bold" if bold else "normal")

    def _setup_geometry(self) -> None:
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        w = min(self.P(1120), sw - self.P(24))
        h = min(self.P(760), sh - self.P(88))
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - self.P(10))
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.minsize(min(self.P(900), sw), min(self.P(620), sh))

    def _setup_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Card.TCheckbutton", background=COLORS["card"], foreground=COLORS["text"],
                        font=self.font(10), padding=self.P(2))
        style.configure("Bg.TCheckbutton", background=COLORS["bg"], foreground=COLORS["text"],
                        font=self.font(10), padding=self.P(2))
        style.map("Card.TCheckbutton", background=[("active", COLORS["card"])],
                  foreground=[("active", COLORS["accent"])])
        style.map("Bg.TCheckbutton", background=[("active", COLORS["bg"])],
                  foreground=[("active", COLORS["accent"])])
        style.configure("TScrollbar", background=COLORS["border"], troughcolor=COLORS["bg"],
                        arrowcolor=COLORS["muted"], bordercolor=COLORS["bg"])
        style.map("TScrollbar", background=[("active", COLORS["border_hi"])])

    def _bring_to_front(self) -> None:
        """全屏浏览器会盖住新窗口：先置顶，再把焦点抢过来，1.2 秒后取消置顶。"""
        try:
            self.root.attributes("-topmost", True)
            self.root.lift()
            self.root.focus_force()
            self.root.after(1200, lambda: self.root.attributes("-topmost", False))
        except tk.TclError:
            pass

    def _write_launch_mark(self) -> None:
        """记录一次成功启动，便于排查"双击没反应"。"""
        try:
            log_dir = config.ROOT / "logs"
            log_dir.mkdir(exist_ok=True)
            with open(log_dir / "ui_launch.log", "a", encoding="utf-8") as f:
                import datetime
                f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} 窗口已打开 "
                        f"(scale={self.scale:.2f}, python={sys.executable})\n")
        except Exception:
            pass

    # ------------------------------------------------------------ 布局
    def _build_layout(self) -> None:
        """牛皮纸布局：标题栏 + 平台卡片网格 + 底部操作栏 + 执行记录。

        每个平台一张卡，卡上直接显示自己的定时任务状态；
        卡片列数随窗口宽度自适应（4/3/2/1 列），小屏也能读。
        """
        self.root.grid_columnconfigure(0, weight=1)
        self.root.grid_rowconfigure(0, weight=0)
        self.root.grid_rowconfigure(1, weight=0)
        self.root.grid_rowconfigure(2, weight=0)
        self.root.grid_rowconfigure(3, weight=1, minsize=self.P(120))

        self._build_header()

        body = tk.Frame(self.root, bg=COLORS["bg"])
        body.grid(row=1, column=0, sticky="new", padx=self.P(24), pady=(self.P(12), 0))
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(1, weight=0)

        # 顶部：进度 + 平台卡片网格（列数自适应）
        head = tk.Frame(body, bg=COLORS["bg"])
        head.grid(row=0, column=0, sticky="ew", pady=(0, self.P(10)))
        self.progress_label = tk.Label(head, text="", font=self.font(9), bg=COLORS["bg"],
                                       fg=COLORS["text"], anchor="w")
        self.progress_label.pack(side="left")
        for text, state in (("全不选", False), ("全选", True)):
            link = tk.Label(head, text=text, font=self.font(8), bg=COLORS["bg"],
                            fg=COLORS["accent"], cursor="hand2")
            link.pack(side="right", padx=(self.P(12), 0))
            link.bind("<Button-1>", lambda _e, s=state: self._set_all(s))
            link.bind("<Enter>", lambda _e, w=link: w.configure(fg=COLORS["accent2"]))
            link.bind("<Leave>", lambda _e, w=link: w.configure(fg=COLORS["accent"]))

        grid = tk.Frame(body, bg=COLORS["bg"])
        grid.grid(row=1, column=0, sticky="nsew")
        for c in range(4):
            grid.grid_columnconfigure(c, weight=1, uniform="card")
        self.cards_holder = grid
        for spec in platforms.all_specs():
            self._build_grid_card(spec)
        self._grid_cols = 4

        # 底部操作栏
        actions = tk.Frame(self.root, bg=COLORS["bg"])
        actions.grid(row=2, column=0, sticky="ew", padx=self.P(24), pady=(self.P(12), self.P(6)))
        self.run_button = self._button(actions, "全部签到", self._run_clicked, primary=True)
        self.run_button.pack(side="left")
        self._button(actions, "账号管理", self._open_accounts, primary=False).pack(side="left", padx=(self.P(8), 0))
        self._button(actions, "额度看板", self._open_quota, primary=False).pack(side="left", padx=(self.P(8), 0))
        self._button(actions, "使用教程", self._open_help, primary=False).pack(side="left", padx=(self.P(8), 0))
        self.ready_label = tk.Label(actions, text="", font=self.font(9), bg=COLORS["bg"],
                                    fg=COLORS["muted"])
        self.ready_label.pack(side="left", padx=(self.P(12), 0))

        # 执行记录：一条连续时间线（旧在上、新在下，打开即可见，自动滚到最新）
        self._build_timeline()

    # ------------------------------------------------------------ 纸纹
    def _build_backdrop(self) -> None:
        """整窗垫一层极淡的纸纹：静态颗粒 + 横向纤维，只在尺寸变化时重画一次。

        Tk 没有 alpha，纹理靠把底色和深褐按很小的比例混出来，肉眼是「纸的颗粒感」。
        画布最先创建 = 压在所有面板下面，只在留白处露出来。
        """
        self.backdrop = tk.Canvas(self.root, bg=COLORS["bg"], highlightthickness=0, bd=0)
        self.backdrop.place(x=0, y=0, relwidth=1, relheight=1)
        self.backdrop.bind("<Configure>", self._on_backdrop_configure)
        self._bd_size = (0, 0)

    def _on_backdrop_configure(self, event) -> None:
        if event.width < 80 or event.height < 60:
            return
        if (event.width, event.height) == self._bd_size:
            return
        self._bd_size = (event.width, event.height)
        w, h = event.width, event.height
        try:
            self.backdrop.delete("all")
        except tk.TclError:
            return
        rnd = random.Random(20261207)  # 固定种子：每次打开纹理一致，不"闪"
        # 1) 细颗粒
        for _ in range(1400):
            x = rnd.uniform(0, w)
            y = rnd.uniform(0, h)
            d = rnd.uniform(0.8, 1.8)
            col = theme.mix(COLORS["bg"], "#8A7355", rnd.uniform(0.03, 0.09))
            self.backdrop.create_oval(x, y, x + d, y + d, fill=col, outline="")
        # 2) 几条极淡的横向纤维
        for _ in range(16):
            y = rnd.uniform(0, h)
            col = theme.mix(COLORS["bg"], "#A99270", rnd.uniform(0.03, 0.07))
            self.backdrop.create_line(0, y, w, y + rnd.uniform(-2, 2), fill=col)

    # ------------------------------------------------------------ 响应式
    def _on_root_configure(self, event) -> None:
        if event.widget is not self.root:
            return
        self._reflow_cards(event.width)

    def _reflow_cards(self, width: int | None = None) -> None:
        """按窗口宽度在 4 / 3 / 2 / 1 列之间重排平台卡片。"""
        if not self.panel_cards:
            return
        width = width or self.root.winfo_width()
        unit = max(1, self.P(250) + self.P(12))
        cols = max(1, min(4, width // unit))
        if cols == getattr(self, "_grid_cols", None):
            return
        self._grid_cols = cols
        for c in range(4):
            self.cards_holder.grid_columnconfigure(
                c, weight=1 if c < cols else 0, uniform="card" if c < cols else "")
        for i, spec in enumerate(platforms.all_specs()):
            entry = self.panel_cards.get(spec.key)
            if not entry:
                continue
            row, col = i // cols, i % cols
            for widget in (entry.get("shadow"), entry["card"]):
                if widget is None:
                    continue
                try:
                    widget.grid_configure(row=row, column=col)
                except tk.TclError:
                    pass

    # ------------------------------------------------------------ 标题栏
    def _build_header(self) -> None:
        """标题 + 副标题 + 版本/配置路径/打开文件夹，一条 1px 分隔线收尾。"""
        head = tk.Frame(self.root, bg=COLORS["bg"])
        head.grid(row=0, column=0, sticky="ew", padx=self.P(24), pady=(self.P(16), 0))
        head.grid_columnconfigure(0, weight=1)

        tk.Label(head, text=TITLE_PREFIX, font=self.font(13, True), bg=COLORS["bg"],
                 fg=COLORS["text"], anchor="w").grid(row=0, column=0, sticky="w")
        tk.Label(head, text="勾选要挂的平台，填好凭证，一键签到；也可以给每个平台设每天定点自动跑",
                 font=self.font(9), bg=COLORS["bg"], fg=COLORS["muted"], anchor="w").grid(
            row=1, column=0, sticky="w", pady=(self.P(3), 0))

        right = tk.Frame(head, bg=COLORS["bg"])
        right.grid(row=0, column=1, rowspan=2, sticky="e")
        meta = tk.Frame(right, bg=COLORS["bg"])
        meta.pack(anchor="e")
        link = tk.Label(meta, text="打开项目文件夹", font=self.font(8), bg=COLORS["bg"],
                        fg=COLORS["accent"], cursor="hand2")
        link.pack(side="left", padx=(0, self.P(10)))
        link.bind("<Button-1>", lambda _e: self._open_project_dir())
        link.bind("<Enter>", lambda _e: link.configure(fg=COLORS["accent2"]))
        link.bind("<Leave>", lambda _e: link.configure(fg=COLORS["accent"]))
        tk.Label(meta, text=f"v{VERSION}", font=self.font(8), bg=COLORS["bg"],
                 fg=COLORS["muted"]).pack(side="left")
        tk.Label(right, text="配置 " + self.path, font=self.font(8), bg=COLORS["bg"],
                 fg=COLORS["muted"], anchor="e").pack(anchor="e", pady=(self.P(3), 0))

        tk.Frame(head, bg=COLORS["border"], height=1).grid(
            row=2, column=0, columnspan=2, sticky="ew", pady=(self.P(10), 0))

    # ------------------------------------------------------------ 按钮
    def _button(self, parent, text, command, primary: bool):
        """平面按钮：主按钮实色牛皮棕，次按钮浅纸底细描边；不要渐变和位移。"""
        return tk.Button(
            parent, text=text, command=command, font=self.font(9),
            bd=0, relief="flat", cursor="hand2",
            bg=COLORS["accent"] if primary else COLORS["inset"],
            fg="#FFFFFF" if primary else COLORS["text"],
            activebackground=COLORS["accent2"] if primary else COLORS["card_hi"],
            activeforeground="#FFFFFF" if primary else COLORS["text"],
            disabledforeground=COLORS["muted"],
            highlightthickness=0 if primary else 1,
            highlightbackground=COLORS["border"],
            padx=self.P(14), pady=self.P(5))

    def _build_grid_card(self, spec, index: int = 0) -> None:
        """平台卡片：编号 + 名称 + 开关 / 状态 / 账号信息 / 定时状态 / 签到按钮。"""
        idx = platforms.all_specs().index(spec) + 1
        row, col = (idx - 1) // 4, (idx - 1) % 4
        # 纸面投影：同格里先垫一层更深的底，卡片盖在上面，右下露出 3px 柔边
        shadow = tk.Frame(self.cards_holder, bg=COLORS["shadow"])
        shadow.grid(row=row, column=col, sticky="nsew",
                    padx=(self.P(3), self.P(9)), pady=(self.P(3), self.P(9)))
        card = tk.Frame(self.cards_holder, bg=COLORS["card"], highlightthickness=1,
                        highlightbackground=COLORS["border"], cursor="hand2")
        card.grid(row=row, column=col, sticky="nsew",
                  padx=(0, self.P(12)), pady=(0, self.P(12)))
        card.grid_columnconfigure(1, weight=1)

        # 第一行：编号 + 名称 + 开关
        top = tk.Frame(card, bg=COLORS["card"])
        top.grid(row=0, column=0, columnspan=3, sticky="ew", padx=self.P(10), pady=(self.P(9), 0))
        badge = tk.Label(top, text=f"{idx:02d}", font=self.font(8), bg=COLORS["card_hi"],
                         fg=COLORS["muted"], padx=self.P(4))
        badge.pack(side="left")
        name = tk.Label(top, text=spec.label, font=self.font(10, True), bg=COLORS["card"],
                        fg=COLORS["text"], anchor="w", cursor="hand2")
        name.pack(side="left", padx=(self.P(6), 0))

        chk_var = tk.BooleanVar(value=bool(self.form["enabled"][spec.key]))
        toggle = tk.Label(top, text="启用" if chk_var.get() else "停用", font=self.font(8),
                          bg=COLORS["card"], fg=COLORS["accent"] if chk_var.get() else COLORS["muted"],
                          cursor="hand2")
        toggle.pack(side="right")
        toggle.bind("<Button-1>", lambda _e, k=spec.key: self._toggle_enabled(k))

        # 第二行：签到状态
        status = tk.Label(card, text="", font=self.font(9), bg=COLORS["card"],
                          fg=COLORS["muted"], anchor="w")
        status.grid(row=1, column=0, columnspan=3, sticky="w", padx=self.P(10), pady=(self.P(7), 0))

        # 第三行：账号/连续信息
        detail = tk.Label(card, text="—", font=self.font(8), bg=COLORS["card"],
                          fg=COLORS["muted"], anchor="w")
        detail.grid(row=2, column=0, columnspan=3, sticky="w", padx=self.P(10), pady=(self.P(3), 0))

        # 第四行：定时任务状态（可点击设置）
        sched = tk.Label(card, text="未设置定时任务", font=self.font(8),
                         bg=COLORS["card"], fg=COLORS["muted"], anchor="w", cursor="hand2")
        sched.grid(row=3, column=0, columnspan=3, sticky="w", padx=self.P(10), pady=(self.P(6), 0))
        sched.bind("<Button-1>", lambda _e, k=spec.key: self._open_schedule(k))

        # 第五行：立即签到 + 设置
        btn_row = tk.Frame(card, bg=COLORS["card"])
        btn_row.grid(row=4, column=0, columnspan=3, sticky="ew", padx=self.P(10), pady=(self.P(9), self.P(10)))
        go = tk.Button(btn_row, text="立即签到", command=lambda k=spec.key: self._run_one(k),
                       font=self.font(8, True), bd=0, cursor="hand2",
                       bg=COLORS["accent"], fg="#FFFFFF", activebackground=COLORS["accent2"],
                       activeforeground="#FFFFFF", highlightthickness=0, padx=self.P(8), pady=self.P(4))
        go.pack(side="left")
        setup = tk.Button(btn_row, text="设置", command=lambda k=spec.key: self._select(k),
                          font=self.font(8), bd=0, cursor="hand2",
                          bg=COLORS["inset"], fg=COLORS["muted"], activebackground=COLORS["card_hi"],
                          activeforeground=COLORS["text"], highlightthickness=1,
                          highlightbackground=COLORS["border"], padx=self.P(8), pady=self.P(4))
        setup.pack(side="left", padx=(self.P(6), 0))

        # 卡片交互：点卡片主体选中（打开设置窗口），开关单独处理
        for widget in (card, name, status):
            widget.bind("<Button-1>", lambda _e, k=spec.key: self._select(k))
        card.bind("<Enter>", lambda _e, k=spec.key: self._card_hover(k, True))
        card.bind("<Leave>", lambda _e, k=spec.key: self._card_hover(k, False))

        self.panel_cards[spec.key] = {
            "card": card, "shadow": shadow, "check": chk_var, "mark": toggle, "status": status,
            "name": name, "detail": detail, "sched": sched,
        }

    def _card_hover(self, key: str, entered: bool) -> None:
        """悬停只把描边提亮一档，选中卡保持主色描边。"""
        entry = self.panel_cards.get(key)
        if entry is None or key == self.current:
            return
        try:
            entry["card"].configure(
                highlightbackground=COLORS["border_hi"] if entered else COLORS["border"])
        except tk.TclError:
            pass

    # ------------------------------------------------------------ 卡片交互
    def _sync_today_results(self, event=None) -> None:
        """回到窗口时重拉当天真实结果：定时任务/异步到账不能停留在打开界面那一刻。"""
        if event is not None and event.widget is not self.root:
            return
        if self.running:
            return
        now = time.monotonic()
        if now - self._last_recheck > 60.0 and not self._recheck_busy:
            self._recheck_busy = True
            self._last_recheck = now
            threading.Thread(target=self._recheck_worker,
                             args=(self.cfg,), daemon=True).start()
        if now - self._last_sync < 5.0:
            return
        self._last_sync = now
        if date.today() != self._results_day:
            self.results.clear()  # 跨天后昨天的「签到成功」不能继续当今天的状态
            self._results_day = date.today()
        changed = False
        for key, record in history.today_results().items():
            current = self.results.get(key)
            if current is None or (current.status, current.message, current.credits) != (
                    record.status, record.message, record.credits):
                self.results[key] = record
                changed = True
        if changed:
            self._refresh_cards()
            self._load_timeline()

    def _recheck_worker(self, cfg: dict) -> None:
        """后台复查异步受理的签到；只读任务面板，不触发领取。"""
        try:
            client = runner.build_client(cfg)
            for spec in platforms.all_specs():
                fn = getattr(spec, "recheck", None)
                if callable(fn):
                    fn(client)
        except Exception as exc:
            self.queue.put(("log", f"延迟复查异常：{type(exc).__name__}: {exc}", "err"))
        finally:
            self.queue.put(("recheck", None))

    def _refresh_cards(self) -> None:
        for spec in platforms.all_specs():
            entry = self.panel_cards[spec.key]
            entry["check"].set(bool(self.form["enabled"][spec.key]))
            on = entry["check"].get()
            entry["mark"].configure(text="启用" if on else "停用",
                                    fg=COLORS["accent"] if on else COLORS["muted"])
            text, color = self._card_status(spec.key)
            entry["status"].configure(text=text, fg=color)
            # 账号信息行
            entry["detail"].configure(text=self._card_detail(spec.key))
            # 定时任务行：每个平台独立，未勾选平台不能设置
            entry["sched"].configure(text=self._card_schedule_text(spec.key),
                                     fg=self._card_schedule_color(spec.key))
            # 选中的卡用 1px 主色描边标出（不做呼吸）
            entry["card"].configure(
                highlightbackground=COLORS["accent"] if spec.key == self.current
                else COLORS["border"])

        enabled = settings.enabled_platforms(self.form)
        ready = [p for p in enabled if settings.ready(self.form, p)]
        done = sum(1 for p in enabled if p in self.results and self.results[p].is_ok)
        self.progress_label.configure(
            text=f"今日进度 {done}/{len(enabled)} 已完成 · {len(enabled)} 个平台已启用")
        self.ready_label.configure(
            text=f"{len(ready)} 个平台可以直接跑",
            fg=COLORS["err"] if enabled and not ready else COLORS["muted"])

    def _card_detail(self, key: str) -> str:
        """卡片第三行：账号数 / 连续天数。

        多账号平台直接读配置里的账号数（已添加的账号），不再只看当前客户端登录态——
        这样主界面就能一眼看到"N 个账号"，而不用进二级设置窗口。
        """
        spec = platforms.get(key)
        parts = []
        if spec.batch_mode in ("runner", "native"):
            raw = ((self.cfg.get(key) or {}).get("accounts") or [])
            count = len(raw) if isinstance(raw, list) else 0
            if count:
                parts.append(f"{count} 个账号")
            else:
                parts.append("未添加账号")
        else:
            state = self._login_state_for(key)
            if getattr(state, "ok", False):
                parts.append(f"账号 {getattr(state, 'account', '') or '已登录'}")
        result = self.results.get(key)
        if result is not None and result.is_ok:
            d = result.detail or {}
            streak = d.get("streak_days")
            if streak:
                parts.append(f"连续 {streak} 天")
        return " · ".join(parts) if parts else "—"

    def _card_schedule_text(self, key: str) -> str:
        info = (self.task_infos or {}).get(key)
        if info is not None and info.error:
            return "定时任务状态未确认"
        if info is not None and info.registered:
            when = info.time_text or ""
            return f"每天 {when} 自动签到" if when else "已设置定时任务"
        return "未设置定时任务"

    def _card_schedule_color(self, key: str) -> str:
        info = (self.task_infos or {}).get(key)
        if info is not None and info.error:
            return COLORS["err"]
        if info is not None and info.registered:
            return COLORS["ok"]
        return COLORS["muted"]

    def _card_status(self, key: str) -> tuple[str, str]:
        result = self.results.get(key)
        if result is not None:
            return STATUS_CN.get(result.status.value, result.status.value), {
                Status.OK: COLORS["ok"], Status.ALREADY: COLORS["muted"],
                Status.NEED_SETUP: COLORS["warn"], Status.SKIPPED: COLORS["muted"],
            }.get(result.status, COLORS["err"])
        if not self.form["enabled"][key]:
            return "未启用", COLORS["muted"]
        if settings.ready(self.form, key):
            return "已就绪", COLORS["ok"]
        return "待配置", COLORS["warn"]

    def _toggle_enabled(self, key: str) -> None:
        # 单独切换：先翻转状态，再同步到配置；不能只读取当前值。
        value = settings.toggle_platform(self.form, key)
        self.panel_cards[key]["check"].set(value)
        self.results.pop(key, None)
        self._refresh_cards()
        self._save(silent=True)

    def _set_all(self, enabled: bool) -> None:
        """全选 / 全不选：一次勾选多个平台（签到时会按勾选批量跑）。"""
        for spec in platforms.all_specs():
            self.form["enabled"][spec.key] = bool(enabled)
            self.results.pop(spec.key, None)
        self._refresh_cards()
        self._render_detail()
        self._save(silent=True)

    def _select(self, key: str) -> None:
        """点卡片「设置」：弹出该平台的独立设置窗口（网格布局不再有右侧常驻详情）。"""
        self.current = key
        self._refresh_cards()
        spec = platforms.get(key)
        old = getattr(self, "detail_window", None)
        if old is not None and getattr(old, "alive", False):
            try:
                old.title("平台设置 · " + spec.label)
                old.lift()
                self._render_detail()
                return
            except tk.TclError:
                pass
        win = tk.Toplevel(self.root)
        win.title("平台设置 · " + spec.label)
        win.configure(bg=COLORS["card"])
        win.transient(self.root)
        win.minsize(self.P(560), self.P(520))
        win.protocol("WM_DELETE_WINDOW", lambda: self._close_detail(win))
        holder = tk.Frame(win, bg=COLORS["card"])
        holder.pack(fill="both", expand=True)
        self.detail_window = win
        self.detail = holder
        self._center_window(win, self.P(760), self.P(620))
        self._render_detail()
        if not (self.cfg.get("ui") or {}).get("accessible", False):
            fx.disable_uia_for(win)

    def _close_detail(self, win) -> None:
        try:
            self._save(silent=True)
        except Exception:
            pass
        win.destroy()

    def _center_window(self, win, w: int, h: int) -> None:
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2)
        win.geometry(f"{w}x{h}+{x}+{y}")

    # ------------------------------------------------------------ 详情面板
    def _render_detail(self) -> None:
        if not hasattr(self, "detail") or self.detail is None:
            return
        for child in self.detail.winfo_children():
            child.destroy()
        spec = platforms.get(self.current)

        head = tk.Frame(self.detail, bg=COLORS["card"])
        head.pack(fill="x", padx=self.P(20), pady=(self.P(20), 0))
        tk.Label(head, text=spec.label, font=self.font(13, True), bg=COLORS["card"],
                 fg=COLORS["text"], anchor="w").pack(fill="x")
        tk.Label(head, text=spec.description, font=self.font(9), bg=COLORS["card"],
                 fg=COLORS["muted"], anchor="w", justify="left",
                 wraplength=self.P(680)).pack(fill="x", pady=(self.P(6), 0))

        if spec.login_state is not None or spec.login_hint:
            self._build_login_box(spec)

        if spec.batch_mode == "runner" and callable(spec.capture_credential):
            self._build_accounts_box(spec)

        fields = tk.Frame(self.detail, bg=COLORS["card"])
        fields.pack(fill="x", padx=self.P(20), pady=(self.P(14), 0))
        fields.grid_columnconfigure(1, weight=1)

        row = 0
        for fld in spec.fields:
            if fld.advanced and not self.show_advanced:
                continue
            row = self._build_field(fields, spec, fld, row)

        self._build_actions(fields, spec, row + 1)

        result_box = tk.Frame(self.detail, bg=COLORS["inset"], highlightthickness=1,
                              highlightbackground=COLORS["border"])
        result_box.pack(side="bottom", fill="x", padx=self.P(20), pady=(self.P(10), self.P(18)))
        tk.Label(result_box, text="最近一次结果", font=self.font(8), bg=COLORS["inset"],
                 fg=COLORS["muted"], anchor="w").pack(fill="x", padx=self.P(12), pady=(self.P(8), 0))
        result = self.results.get(spec.key)
        text = "还没跑过" if result is None else f"{STATUS_CN.get(result.status.value, '')} · {result.message}"
        tk.Label(result_box, text=text, font=self.font(9), bg=COLORS["inset"],
                 fg=COLORS["text"] if result else COLORS["muted"], anchor="w", justify="left",
                 wraplength=self.P(660)).pack(fill="x", padx=self.P(12), pady=(self.P(2), self.P(10)))

    def _build_field(self, parent, spec, fld, row: int) -> int:
        tk.Label(parent, text=fld.label, font=self.font(9), bg=COLORS["card"],
                 fg=COLORS["text"], anchor="w").grid(row=row, column=0, sticky="w",
                                                     padx=(0, self.P(12)), pady=(self.P(8), 0))
        var = self.vars[spec.key][fld.key]

        if fld.kind == "bool":
            holder = tk.Frame(parent, bg=COLORS["card"])
            holder.grid(row=row, column=1, sticky="w", pady=(self.P(8), 0))
            mark = tk.Label(holder, text="☑" if var.get() else "☐", font=self.font(12),
                            bg=COLORS["card"],
                            fg=COLORS["accent"] if var.get() else COLORS["muted"], cursor="hand2")
            mark.pack(side="left")
            tk.Label(holder, text="开启", font=self.font(9), bg=COLORS["card"],
                     fg=COLORS["text"], cursor="hand2").pack(side="left", padx=(self.P(4), 0))
            holder.bind("<Button-1>", lambda _e, v=var, m=mark: self._toggle_bool(v, m))
            mark.bind("<Button-1>", lambda _e, v=var, m=mark: self._toggle_bool(v, m))
            return row + 1

        entry = tk.Entry(parent, textvariable=var, font=self.font(9), bg=COLORS["inset"],
                         fg=COLORS["text"], insertbackground=COLORS["accent"], relief="flat",
                         highlightthickness=1, highlightbackground=COLORS["border"],
                         highlightcolor=COLORS["accent"],
                         show="*" if fld.kind == "secret" else "")
        entry.grid(row=row, column=1, sticky="ew", pady=(self.P(8), 0), ipady=self.P(3))
        # 聚焦提示交给 highlightcolor（Tk 原生），不做颜色过渡动画

        buttons = tk.Frame(parent, bg=COLORS["card"])
        buttons.grid(row=row, column=2, sticky="w", padx=(self.P(8), 0), pady=(self.P(8), 0))
        if fld.kind == "secret":
            self._button(buttons, "粘贴剪贴板", lambda k=spec.key, f=fld: self._paste(k, f),
                         primary=False).pack(side="left")
        if fld.kind == "path":
            self._button(buttons, "选择 exe", lambda k=spec.key, f=fld: self._browse_path(k, f),
                         primary=False).pack(side="left")

        if fld.hint:
            tk.Label(parent, text=fld.hint, font=self.font(8), bg=COLORS["card"], fg=COLORS["muted"],
                     anchor="w", justify="left", wraplength=self.P(560)).grid(
                row=row + 1, column=1, columnspan=2, sticky="w", pady=(self.P(2), 0))
            return row + 2
        return row + 1

    def _build_actions(self, parent, spec, row: int) -> None:
        if not spec.actions:
            return
        bar = tk.Frame(parent, bg=COLORS["card"])
        bar.grid(row=row, column=0, columnspan=3, sticky="w", pady=(self.P(14), 0))
        for action in spec.actions:
            if action == "login" and spec.login_url:
                b = self._button(bar, "打开登录页", lambda u=spec.login_url: webbrowser.open(u),
                                 primary=False)
            elif action == "teach":
                b = self._button(bar, "校准点击位置", lambda k=spec.key: self._teach(k), primary=False)
            elif action == "probe":
                b = self._button(bar, "自动探测路径", lambda k=spec.key: self._probe(k), primary=False)
            elif action == "open_client":
                b = self._button(bar, "现在打开", lambda k=spec.key: self._open_client(k), primary=False)
            else:
                continue
            b.pack(side="left", padx=(0, self.P(8)))

    def _login_state_for(self, key: str):
        if key not in self.login_cache:
            self.login_cache[key] = platforms.get(key).detect_login()
        return self.login_cache[key]

    def _refresh_login(self) -> None:
        self.login_cache.clear()
        self._render_detail()
        self._refresh_cards()

    def _toggle_advanced(self) -> None:
        self.show_advanced = not self.show_advanced
        self._render_detail()

    def _build_login_box(self, spec) -> None:
        """「登录一次就行」这一区的界面：显示当前是不是已经读到登录态。"""
        box = tk.Frame(self.detail, bg=COLORS["bg_soft"], highlightthickness=1,
                       highlightbackground=COLORS["border"])
        box.pack(fill="x", padx=self.P(20), pady=(self.P(12), 0))
        state = self._login_state_for(spec.key) if spec.login_state is not None else None
        if state is None:
            text, color = (spec.login_hint or "该平台不需要登录"), COLORS["muted"]
        elif state.ok:
            who = ""
            if state.account:
                acct = state.account if len(state.account) <= 20 else state.account[:8] + "…"
                who = f" · {acct}"
            text, color = f"已登录{who}（凭证自动读取，不用填任何东西）", COLORS["ok"]
        else:
            text, color = f"未登录：{state.message or spec.login_hint}", COLORS["warn"]

        row = tk.Frame(box, bg=COLORS["bg_soft"])
        row.pack(fill="x", padx=self.P(12), pady=self.P(8))
        tk.Label(row, text="登录状态", font=self.font(8), bg=COLORS["bg_soft"],
                 fg=COLORS["muted"]).pack(side="left")
        tk.Label(row, text=text, font=self.font(9), bg=COLORS["bg_soft"], fg=color, anchor="w",
                 justify="left", wraplength=self.P(400)).pack(side="left", padx=(self.P(10), 0), fill="x")

        if spec.login_state is not None:
            self._button(row, "刷新", self._refresh_login, primary=False).pack(side="right")
        if any(fld.advanced for fld in spec.fields):
            toggle = tk.Label(row, text=("收起高级项" if self.show_advanced else "显示高级项"),
                              font=self.font(8), bg=COLORS["bg_soft"], fg=COLORS["accent"], cursor="hand2")
            toggle.pack(side="right", padx=(0, self.P(10)))
            toggle.bind("<Button-1>", lambda _e: self._toggle_advanced())
            toggle.bind("<Enter>", lambda _e: toggle.configure(fg=COLORS["accent2"]))
            toggle.bind("<Leave>", lambda _e: toggle.configure(fg=COLORS["accent"]))

    # ---------------------------------------------------------- 多账号管理
    def _build_accounts_box(self, spec) -> None:
        """批量账号区：列出快照账号、勾选参与、抓取新账号、删除。"""
        from ..core import accounts as account_store
        box = tk.Frame(self.detail, bg=COLORS["bg_soft"], highlightthickness=1,
                       highlightbackground=COLORS["border"])
        box.pack(fill="x", padx=self.P(20), pady=(self.P(10), 0))

        head = tk.Frame(box, bg=COLORS["bg_soft"])
        head.pack(fill="x", padx=self.P(12), pady=(self.P(8), 0))
        tk.Label(head, text="批量账号", font=self.font(9, True), bg=COLORS["bg_soft"],
                 fg=COLORS["text"], anchor="w").pack(side="left")
        tk.Label(head, text="（先抓取验证，再切换下一个账号）", font=self.font(8),
                 bg=COLORS["bg_soft"], fg=COLORS["muted"], anchor="w").pack(side="left",
                                                                       padx=(self.P(6), 0))
        self._button(head, "抓取当前账号", lambda k=spec.key: self._capture_account(k),
                     primary=True).pack(side="right")

        items = settings.platform_accounts(self.cfg, spec.key)
        if not items:
            tk.Label(box, text="还没有账号。登录一个账号后点「抓取当前账号」，再切换下一个继续。",
                     font=self.font(8), bg=COLORS["bg_soft"], fg=COLORS["muted"], anchor="w",
                     justify="left", wraplength=self.P(560)).pack(
                fill="x", padx=self.P(12), pady=(self.P(4), self.P(10)))
            return

        for item in items:
            row = tk.Frame(box, bg=COLORS["bg_soft"])
            row.pack(fill="x", padx=self.P(12), pady=(self.P(4), 0))
            aid = str(item.get("id") or "")
            enabled = bool(item.get("enabled", True))
            mark = tk.Label(row, text="☑" if enabled else "☐", font=self.font(11),
                            bg=COLORS["bg_soft"],
                            fg=COLORS["accent"] if enabled else COLORS["muted"], cursor="hand2")
            mark.pack(side="left")
            label = str(item.get("label") or aid)
            has = bool(account_store.load_credential(spec.key, aid))
            state_txt = ("凭证已存" if has else "无快照") + (
                f" · {item.get('fetched_at')}" if item.get("fetched_at") else "")
            tk.Label(row, text=f"{label}  ", font=self.font(9), bg=COLORS["bg_soft"],
                     fg=COLORS["text"], anchor="w").pack(side="left")
            tk.Label(row, text=state_txt, font=self.font(8), bg=COLORS["bg_soft"],
                     fg=COLORS["ok"] if has else COLORS["warn"], anchor="w").pack(side="left")
            self._button(row, "删除", lambda k=spec.key, a=aid: self._remove_account(k, a),
                         primary=False).pack(side="right")
            toggle = lambda e, k=spec.key, a=aid, m=mark: self._toggle_account(k, a, m)
            mark.bind("<Button-1>", toggle)
            row.bind("<Button-1>", toggle)

    def _toggle_account(self, key: str, account_id: str, mark) -> None:
        items = settings.platform_accounts(self.cfg, key)
        for item in items:
            if str(item.get("id")) == account_id:
                item["enabled"] = not bool(item.get("enabled", True))
                mark.configure(text="☑" if item["enabled"] else "☐",
                               fg=COLORS["accent"] if item["enabled"] else COLORS["muted"])
                break
        settings.save_config(self.path, settings.set_platform_accounts(self.cfg, key, items))
        self.cfg = config.load(self.path)

    def _capture_account(self, key: str) -> None:
        """抓当前登录凭证存快照（登录后调用；只读验证由 verify 在签到时做）。"""
        from ..core import accounts as account_store
        spec = platforms.get(key)
        if self._selftest:
            return
        try:
            state = spec.capture_credential()
        except Exception as e:
            messagebox.showerror("抓取失败", f"{type(e).__name__}: {e}")
            return
        if not isinstance(state, LoginState) or not state.ok or not state.data:
            messagebox.showwarning("没读到登录凭证",
                                   (state.message if isinstance(state, LoginState) else "抓取失败")
                                   + "\n请先在对应客户端登录一个账号，再点抓取。")
            return
        cred = dict(state.data)
        seed = str(cred.get("account_id") or cred.get("uid") or "") or str(cred.get("token") or "")
        aid = account_store.new_id(key, seed=seed)
        label_fn = getattr(spec, "account_label", None)
        label = label_fn(cred) if callable(label_fn) else (state.account or aid)
        account_store.save_credential(key, aid, cred)
        items = settings.platform_accounts(self.cfg, key)
        if not any(str(it.get("id")) == aid for it in items):
            items.append(account_store.to_config(account_store.AccountRef(
                id=aid, label=label, source="client",
                fetched_at=time.strftime("%Y-%m-%d %H:%M:%S"))))
        settings.save_config(self.path, settings.set_platform_accounts(self.cfg, key, items))
        self.cfg = config.load(self.path)
        self.login_cache.clear()
        self._render_detail()
        self._log(f"已抓取账号「{label}」到 {spec.label}，可切换下一个账号继续", "ok")
        if spec.add_account_hint:
            messagebox.showinfo("继续添加", spec.add_account_hint)

    def _remove_account(self, key: str, account_id: str) -> None:
        from ..core import accounts as account_store
        if self._selftest:
            return
        if not messagebox.askyesno("删除账号", f"移除账号快照 {account_id}？（不会动客户端数据）"):
            return
        items = [it for it in settings.platform_accounts(self.cfg, key)
                 if str(it.get("id")) != account_id]
        account_store.delete_credential(key, account_id)
        settings.save_config(self.path, settings.set_platform_accounts(self.cfg, key, items))
        self.cfg = config.load(self.path)
        self._render_detail()
        self._log("已移除账号快照", "muted")

    def _toggle_bool(self, var, mark) -> None:
        var.set(not bool(var.get()))
        mark.configure(text="☑" if var.get() else "☐",
                       fg=COLORS["accent"] if var.get() else COLORS["muted"])

    # ------------------------------------------------------------ 字段动作
    def _paste(self, key: str, fld) -> None:
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            self._log("剪贴板是空的，先复制凭证再点粘贴", "err")
            return
        self.vars[key][fld.key].set(text.strip())
        self._log(f"已粘贴到 {platforms.get(key).label} · {fld.label}（长度 {len(text.strip())}）", "muted")

    def _browse_path(self, key: str, fld) -> None:
        path = filedialog.askopenfilename(title="选择客户端可执行文件",
                                          filetypes=[("可执行文件", "*.exe"), ("所有文件", "*.*")])
        if path:
            self.vars[key][fld.key].set(path)

    def _probe(self, key: str) -> None:
        path = apps.resolve_doubao("")
        if not path:
            self._log("没探测到豆包客户端，请手动选择 exe", "err")
            return
        for fld in platforms.get(key).fields:
            if fld.kind == "path":
                self.vars[key][fld.key].set(path)
        self._log(f"已探测到：{path}", "ok")

    def _open_client(self, key: str) -> None:
        spec = platforms.get(key)
        path = ""
        for fld in spec.fields:
            if fld.kind == "path":
                path = apps.resolve_doubao(self.vars[key][fld.key].get())
        if not path:
            self._log("还没有可用路径，先探测或手填", "err")
            return
        ok = apps.launch(path)
        self._log(("已打开：" if ok else "打开失败：") + path, "ok" if ok else "err")

    def _teach(self, key: str) -> None:
        spec = platforms.get(key)
        messagebox.showinfo("校准点击位置",
                            "点确定后 5 秒内，把鼠标移到客户端的「签到 / 领取」按钮上，别动鼠标。")
        try:
            self.root.iconify()
        except tk.TclError:
            pass
        threading.Thread(target=self._teach_worker, args=(key,), daemon=True).start()

    def _teach_worker(self, key: str) -> None:
        try:
            point = gui_mod.record_point(key)
        except gui_mod.GuiUnavailable as e:
            self.queue.put(("log", f"无法校准：{e}", "err"))
            return
        except Exception as e:
            self.queue.put(("log", f"校准失败：{type(e).__name__}: {e}", "err"))
            return
        self.queue.put(("teach", (key, point)))

    def _apply_teach(self, key: str, point: dict) -> None:
        if not point.get("window"):
            self._log("没抓到窗口，校准失败", "err")
            return
        self.cfg.setdefault(key, {})["gui_click"] = point
        # 校准即启用点击兜底，避免保存配置时被表单默认值关掉
        self.cfg[key]["gui_fallback"] = True
        if "gui_fallback" in self.form[key]:
            self.form[key]["gui_fallback"] = True
        self.form[key]["gui_click_ready"] = True
        self._save(silent=True)
        self._log(f"已校准：窗口「{point['window']}」 位置 {point['x_ratio']:.2f}/{point['y_ratio']:.2f}", "ok")
        self._render_detail()
        self._refresh_cards()
        try:
            self.root.deiconify()
            self.root.lift()
        except tk.TclError:
            pass

    # ------------------------------------------------------------ 保存
    def _collect(self) -> dict:
        self.form["enabled"] = {k: bool(self.panel_cards[k]["check"].get()) for k in self.form["enabled"]}
        for spec in platforms.all_specs():
            for fld in spec.fields:
                self.form[spec.key][fld.key] = self.vars[spec.key][fld.key].get()
        return self.form

    def _save(self, silent: bool = False) -> bool:
        time_text = (self.time_var.get() or "").strip()
        if not settings.validate_time(time_text):
            if not silent:
                messagebox.showwarning("时间格式不对", "每日执行时间要写成 HH:MM，例如 10:10。")
            return False
        self.cfg = settings.apply_form(self.cfg, self._collect())
        self.cfg.setdefault("ui", {})["time"] = time_text
        settings.save_config(self.path, self.cfg)
        self.form = settings.form_from_config(self.cfg)
        self._refresh_cards()
        if not silent:
            self._log(f"配置已保存：{self.path}", "muted")
        return True

    def _save_clicked(self) -> None:
        if self._save():
            self._render_detail()

    def _open_project_dir(self) -> None:
        try:
            os.startfile(str(config.ROOT))  # noqa: S606 - Windows 打开资源管理器
        except Exception as e:
            self._log(f"打不开文件夹：{e}", "err")

    def _open_accounts(self) -> None:
        """打开账号管理窗口（集中展示所有平台账号）；重复点击只把已有窗口提到前面。"""
        from .accounts_view import AccountsManager
        if getattr(self, "accounts_window", None) is not None and self.accounts_window.alive:
            self.accounts_window.win.lift()
            return
        self.accounts_window = AccountsManager(self)

    def _open_quota(self) -> None:
        """打开只读的额度看板；重复点击只把已有窗口提到前面。"""
        from .quota import QuotaDashboard
        if self.quota_window is not None and getattr(self.quota_window, "alive", False):
            self.quota_window.lift()
            return
        self.quota_window = QuotaDashboard(self)

    # ------------------------------------------------------------ 每平台定时任务
    def _open_schedule(self, key: str) -> None:
        """点卡片上的定时行：打开这个平台单独的定时设置窗口。"""
        if not self.form["enabled"].get(key):
            messagebox.showinfo(
                "先启用平台",
                f"「{platforms.get(key).label}」还没勾选启用。\n\n先在卡片上打开这个平台的开关，再设置定时任务。")
            return
        spec = platforms.get(key)
        sched = settings.schedule_of(self.cfg, key)
        info = (self.task_infos or {}).get(key)
        registered = bool(info and info.registered and not info.error)

        win = tk.Toplevel(self.root)
        win.title("定时任务 · " + spec.label)
        win.configure(bg=COLORS["card"])
        win.transient(self.root)
        win.resizable(False, False)
        self._center_window(win, self.P(460), self.P(330))

        tk.Label(win, text=f"{spec.label} · 每天自动签到", font=self.font(11, True),
                 bg=COLORS["card"], fg=COLORS["text"]).pack(anchor="w", padx=self.P(20), pady=(self.P(18), 0))

        # 当前状态：直观展示
        if registered:
            state_text = f"已设置 · 每天 {info.time_text or sched['time']}"
            state_color = COLORS["ok"]
        else:
            state_text = "当前未设置定时任务"
            state_color = COLORS["muted"]
        state_label = tk.Label(win, text=state_text, font=self.font(10, True),
                               bg=COLORS["card"], fg=state_color, anchor="w")
        state_label.pack(anchor="w", padx=self.P(20), pady=(self.P(12), 0))

        if info and info.next_run:
            tk.Label(win, text=f"下次运行：{info.next_run}", font=self.font(8),
                     bg=COLORS["card"], fg=COLORS["muted"], anchor="w").pack(
                anchor="w", padx=self.P(20), pady=(self.P(4), 0))

        # 时间设置
        row = tk.Frame(win, bg=COLORS["card"])
        row.pack(anchor="w", padx=self.P(20), pady=(self.P(16), 0))
        tk.Label(row, text="每天", font=self.font(9), bg=COLORS["card"],
                 fg=COLORS["muted"]).pack(side="left")
        time_var = tk.StringVar(value=sched["time"])
        tk.Entry(row, textvariable=time_var, font=self.font(11), width=7, justify="center",
                 relief="flat", bg=COLORS["inset"], fg=COLORS["text"],
                 insertbackground=COLORS["accent"], highlightthickness=1,
                 highlightbackground=COLORS["border"]).pack(side="left", padx=self.P(6), ipady=self.P(3))
        tk.Label(row, text="HH:MM（24 小时制）", font=self.font(8), bg=COLORS["card"],
                 fg=COLORS["muted"]).pack(side="left")

        hint = tk.Label(win, text="", font=self.font(8), bg=COLORS["card"], fg=COLORS["warn"], anchor="w")
        hint.pack(anchor="w", padx=self.P(20), pady=(self.P(6), 0))

        def do_set():
            want = (time_var.get() or "").strip()
            if not settings.validate_time(want):
                hint.configure(text="时间要写成 HH:MM，例如 10:10")
                return
            if not self._save():
                return
            cmd = settings.task_command(str(config.ROOT), want, key)
            code = self._run_task_command(cmd, f"已设置 {spec.label} 每天 {want} 自动签到")
            if code == 0:
                self.cfg = settings.set_schedule(self.cfg, key, True, want)
                settings.save_config(self.path, self.cfg)
                state_label.configure(text=f"已设置 · 每天 {want}", fg=COLORS["ok"])
                hint.configure(text="")
            win.destroy()

        def do_cancel():
            cmd = settings.remove_task_command(str(config.ROOT), key)
            code = self._run_task_command(cmd, f"已取消 {spec.label} 的定时任务")
            if code == 0:
                self.cfg = settings.set_schedule(self.cfg, key, False, sched["time"])
                settings.save_config(self.path, self.cfg)
            win.destroy()

        btns = tk.Frame(win, bg=COLORS["card"])
        btns.pack(anchor="w", padx=self.P(20), pady=(self.P(20), self.P(18)))
        tk.Button(btns, text="设置定时任务", command=do_set, font=self.font(9, True), bd=0,
                  cursor="hand2", bg=COLORS["accent"], fg="#FFFFFF",
                  activebackground=COLORS["accent2"], highlightthickness=0,
                  padx=self.P(12), pady=self.P(5)).pack(side="left")
        if registered:
            tk.Button(btns, text="取消定时任务", command=do_cancel, font=self.font(9), bd=0,
                      cursor="hand2", bg=COLORS["inset"], fg=COLORS["err"],
                      activebackground=COLORS["card_hi"], highlightthickness=1,
                      highlightbackground=COLORS["border"],
                      padx=self.P(12), pady=self.P(5)).pack(side="left", padx=(self.P(8), 0))
        tk.Button(btns, text="关闭", command=win.destroy, font=self.font(9), bd=0,
                  cursor="hand2", bg=COLORS["card"], fg=COLORS["muted"],
                  highlightthickness=1, highlightbackground=COLORS["border"],
                  padx=self.P(12), pady=self.P(5)).pack(side="left", padx=(self.P(8), 0))

    def _run_task_command(self, cmd: list[str], ok_text: str) -> int:
        """执行 schtasks/ps1 命令，返回退出码。"""
        self._log("执行：" + " ".join(cmd), "muted")
        try:
            code = subprocess.call(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception as e:
            self._log(f"命令启动失败：{type(e).__name__}: {e}", "err")
            self._refresh_task_state()
            return -1
        if code == 0:
            self._log(ok_text, "ok")
        else:
            self._log(f"计划任务命令返回 {code}，定时任务可能没挂上", "err")
        self._refresh_task_state()
        return code

    # ------------------------------------------------------------ 任务状态
    def _refresh_task_state(self) -> None:
        """批量查所有平台的任务状态（后台线程，不卡界面）。"""
        threading.Thread(target=self._task_state_worker, daemon=True).start()

    def _task_state_worker(self) -> None:
        try:
            infos = settings.all_task_states(list(platforms.keys()))
        except Exception as e:
            infos = {k: settings.TaskInfo(error=f"{type(e).__name__}: {e}") for k in platforms.keys()}
        self.queue.put(("task_states", infos))

    def _apply_task_states(self, infos: dict) -> None:
        """把每个平台的任务状态落到卡片上。"""
        self.task_infos = infos
        self._refresh_cards()

    def _open_help(self) -> None:
        """使用教程：指向项目里的说明文档。"""
        messagebox.showinfo(
            "使用教程",
            "1. 先在对应客户端登录一次（WorkBuddy / Qoder / Trae CN / 豆包）\n"
            "2. 打开卡片开关启用平台，点「立即签到」验证\n"
            "3. 点卡片上的「当前未设置定时任务」给这个平台单独设置每天几点自动签到\n"
            "4. 每个平台的定时任务互相独立，可以设不同时间；取消勾选后对应任务不会被触发\n"
            "5. 详细文档见 README.md 和 docs/ 目录")

    # ------------------------------------------------------------ 执行
    def _run_clicked(self) -> None:
        if self.running:
            return
        if not self._save():
            return
        problems = settings.problems(self.form)
        if problems:
            for key, text in problems:
                self._log("待补：" + text, "muted" if key != "*" else "err")
            if not settings.enabled_platforms(self.form):
                messagebox.showwarning("没有可跑的平台", "先勾选至少一个平台，并把凭证补齐。")
                return
        # 界面不再提供「试运行」开关：点「立即签到」就是真签到。
        # 命令行仍保留 --dry-run 供排查使用。
        self._start_run(False)

    def _run_one(self, key: str) -> None:
        """卡片上的「立即签到」：只跑这一个平台。"""
        if self.running:
            return
        if not self.form["enabled"].get(key):
            messagebox.showinfo("未启用", f"先打开「{platforms.get(key).label}」的开关。")
            return
        if not self._save():
            return
        problems = settings.problems(self.form)
        relevant = [text for k, text in problems if k == key]
        if relevant:
            for text in relevant:
                self._log("待补：" + text, "err")
            messagebox.showwarning("还缺配置", f"{platforms.get(key).label}：{relevant[0]}")
            return
        self._start_run(False, only=[key])

    def _start_run(self, dry_run: bool, only: list[str] | None = None) -> None:
        self.running = True
        self.run_only = list(only) if only else None
        self.last_dry_run = bool(dry_run)
        self.run_button.configure(state="disabled", text="执行中…", bg=COLORS["accent_dim"])
        self.status_var.set("")
        self._clear_log()
        names = self.run_only or settings.enabled_platforms(self.form)
        self._log(("开始试运行" if dry_run else "开始签到") + f"（{len(names)} 个平台）", "title")
        cfg = self.cfg
        threading.Thread(target=self._run_worker, args=(cfg, dry_run, self.run_only), daemon=True).start()
        # 队列轮询已在启动时常驻，这里不要重复排程（否则同一条消息会被消费两次）

    def _run_worker(self, cfg: dict, dry_run: bool, only: list[str] | None = None) -> None:
        try:
            client = runner.build_client(cfg)
            if not dry_run:
                for spec in platforms.all_specs():
                    fn = getattr(spec, "recheck", None)
                    if not callable(fn) or (only and spec.key not in only):
                        continue
                    try:
                        fn(client)
                    except Exception as exc:
                        self.queue.put(("log", f"{spec.label} 延迟复查异常：{exc}", "err"))
            results = runner.run_all(
                cfg, client=client, dry_run=dry_run, only=only,
                log=_QueueLogger(self.queue),
                on_result=lambda r: self.queue.put(("result", r)),
            )
            self.queue.put(("done", results))
        except Exception as e:
            self.queue.put(("log", f"执行异常：{type(e).__name__}: {e}", "err"))
            self.queue.put(("done", []))

    def _poll(self) -> None:
        try:
            while True:
                item = self.queue.get_nowait()
                kind = item[0]
                if kind == "log":
                    self._log(item[1], item[2])
                elif kind == "result":
                    result = item[1]
                    self.results[result.platform] = result
                    self._refresh_cards()
                    if result.platform == self.current:
                        self._render_detail()
                elif kind == "done":
                    self._finish_run(item[1])
                elif kind == "teach":
                    self._apply_teach(*item[1])
                elif kind == "task_states":
                    self._apply_task_states(item[1])
                elif kind == "recheck":
                    self._recheck_busy = False
                    self._last_sync = 0.0
                    self._sync_today_results()
        except queue.Empty:
            pass
        # 常驻轮询：定时任务状态查询发生在签到之外，不能只在 running 时才消费队列
        self.root.after(100, self._poll)

    def _finish_run(self, results: list) -> None:
        if results and not getattr(self, "last_dry_run", False):
            try:
                history.append(results, source="manual")
            except Exception as exc:
                self._log(f"写签到历史失败：{type(exc).__name__}: {exc}", "err")
        # 完成后重载时间线：本次记录以统一格式出现在最下面（旧上、新下）
        self._load_timeline()
        if not results:
            self._log("没有平台被执行（可能都没勾选，或都缺配置）", "muted")
        self.running = False
        self.run_button.configure(state="normal", text="全部签到", bg=COLORS["accent"])
        self._refresh_cards()

    # ------------------------------------------------------------ 日志
    def _log(self, text: str, tag: str = "muted") -> None:
        import datetime
        stamp = datetime.datetime.now().strftime("%H:%M:%S")
        self.log.configure(state="normal")
        self.log.insert("end", f"[{stamp}] {text}\n", (tag,))
        self.log.see("end")
        self.log.configure(state="disabled")

    def _clear_log(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    # ------------------------------------------------------------ 执行时间线构建
    def _build_timeline(self) -> None:
        """单一连续时间线：历史 + 实时日志都在同一个 Text，不再分 Tab。"""
        wrap = tk.Frame(self.root, bg=COLORS["bg"])
        wrap.grid(row=3, column=0, sticky="nsew", padx=self.P(24), pady=(0, self.P(16)))
        wrap.grid_columnconfigure(0, weight=1)
        wrap.grid_rowconfigure(1, weight=1)

        # 顶部筛选：轻量文字链接（与「全不选/全选」同款），不用按钮/下拉框
        bar = tk.Frame(wrap, bg=COLORS["bg"])
        bar.grid(row=0, column=0, sticky="ew", pady=(0, self.P(3)))
        tk.Label(bar, text="执行记录", font=self.font(9, True), bg=COLORS["bg"],
                 fg=COLORS["text"]).pack(side="left")
        self.timeline_days = tk.StringVar(value="7")
        self.timeline_source = tk.StringVar(value="all")
        self.timeline_links: list = []
        self._timeline_link(bar, "今天", self.timeline_days, "1", lead="   ")
        self._timeline_link(bar, "7天", self.timeline_days, "7")
        self._timeline_link(bar, "全部", self.timeline_days, "all")
        tk.Label(bar, text="      ", bg=COLORS["bg"]).pack(side="left")
        tk.Label(bar, text="来源", font=self.font(8), bg=COLORS["bg"],
                 fg=COLORS["muted"]).pack(side="left")
        self._timeline_link(bar, "全部", self.timeline_source, "all", lead=" ")
        self._timeline_link(bar, "定时", self.timeline_source, "scheduled")
        self._timeline_link(bar, "手动", self.timeline_source, "manual")
        self._timeline_link(bar, "复查", self.timeline_source, "recheck")

        self.log = tk.Text(wrap, font=self.font(9), bg=COLORS["inset"], fg=COLORS["text"],
                           relief="flat", highlightthickness=1, highlightbackground=COLORS["border"],
                           wrap="word", height=4, padx=self.P(10), pady=self.P(8),
                           insertbackground=COLORS["accent"])
        self.log.grid(row=1, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(wrap, orient="vertical", command=self.log.yview)
        scroll.grid(row=1, column=1, sticky="ns")
        self.log.configure(yscrollcommand=scroll.set)
        for _tag, _color in (("muted", COLORS["muted"]), ("ok", COLORS["ok"]),
                             ("err", COLORS["err"]), ("warn", COLORS["warn"]),
                             ("title", COLORS["text"])):
            self.log.tag_configure(_tag, foreground=_color)
        self.log.configure(state="disabled")

    def _timeline_link(self, parent, text, var, value, lead=" ") -> None:
        """渲染一个轻量筛选文字链接；点击切换并重载时间线。"""
        tk.Label(parent, text=lead + "·" if lead else "", bg=COLORS["bg"],
                 fg=COLORS["muted"], font=self.font(8)).pack(side="left")
        lab = tk.Label(parent, text=text, font=self.font(8), bg=COLORS["bg"],
                       fg=COLORS["muted"], cursor="hand2")
        lab.pack(side="left")
        lab.bind("<Button-1>", lambda _e, v=var, val=value: (v.set(val), self._load_timeline()))
        lab.bind("<Enter>", lambda _e, w=lab: w.configure(fg=COLORS["accent"]))
        lab.bind("<Leave>", lambda _e, w=lab, v=var, val=value: w.configure(
            fg=COLORS["accent2"] if v.get() == val else COLORS["muted"]))
        self.timeline_links.append((lab, var, value))

    # ------------------------------------------------------------ 执行时间线
    def _load_timeline(self) -> None:
        """从磁盘读历史，按「旧上、新下」铺进时间线，并滚到最新一条。"""
        if not hasattr(self, "log"):
            return
        days_text = self.timeline_days.get()
        days = None if days_text == "all" else int(days_text)
        src = self.timeline_source.get()
        source = None if src == "all" else src
        try:
            rows = history.load_records(days=days, source=source)
        except Exception as exc:
            self._log(f"读取执行记录失败：{type(exc).__name__}: {exc}", "err")
            return

        # 刷新筛选链接的高亮态
        for lab, var, val in self.timeline_links:
            lab.configure(fg=COLORS["accent2"] if var.get() == val else COLORS["muted"])

        labels = {s.key: s.label for s in platforms.all_specs()}
        src_cn = {"manual": "手动", "scheduled": "定时", "recheck": "复查", "legacy": "历史"}
        tag_of = {"ok": "ok", "already": "ok", "need_setup": "warn",
                  "failed": "err", "skipped": "muted"}

        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        if not rows:
            self.log.insert("end", "  暂无执行记录 · 完成一次签到后，记录会自动出现在这里", ("muted",))
        else:
            for row in reversed(rows):  # load_records 是倒序（最新在前）→ 反转成旧上、新下
                who = labels.get(row["platform"], row["platform"])
                status = STATUS_CN.get(row["status"], row["status"])
                credits = f"+{row['credits']}" if row["credits"] else "—"
                when = row["at"][5:16]  # MM-DD HH:MM
                head = f"[{when}] {src_cn.get(row['source'], row['source'])}  {who}  {status}  {credits}"
                self.log.insert("end", head + "\n", ("title",))
                msg = (row["message"] or "").strip()
                if msg:
                    self.log.insert("end", "        " + msg + "\n", (tag_of.get(row["status"], "muted"),))
                self.log.insert("end", "\n")
        self.log.see("end")  # 自动滚到最新（最下面）
        self.log.configure(state="disabled")

    # ------------------------------------------------------------ 收尾
    def _on_close(self) -> None:
        self.fx.stop()
        try:
            if not self.running:
                self._save(silent=True)
        except Exception:
            pass
        self.root.destroy()


class _QueueLogger:
    """把 run_all 的日志塞进界面队列。"""

    def __init__(self, q: queue.Queue):
        self.q = q

    def info(self, msg: str, *args) -> None:
        text = msg % args if args else msg
        self.q.put(("log", text, "muted"))


def _write_error_log(exc: BaseException) -> str:
    try:
        log_dir = config.ROOT / "logs"
        log_dir.mkdir(exist_ok=True)
        path = log_dir / "ui_error.log"
        with open(path, "a", encoding="utf-8") as f:
            import datetime
            f.write(f"\n=== {datetime.datetime.now():%Y-%m-%d %H:%M:%S} ===\n")
            f.write("".join(traceback.format_exception(exc)))
        return str(path)
    except Exception:
        return ""


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    selftest = "--selftest" in argv

    _enable_dpi_awareness()
    try:
        app = SignInApp(selftest=selftest)
    except Exception as e:  # 无可用显示 / Tcl 初始化失败
        msg = str(e)
        log_path = _write_error_log(e)
        if "init.tcl" in msg or "Tcl" in msg:
            print("当前 Python 缺少 Tcl/Tk 运行文件（tkinter 用不了），开不了窗口。")
            print("换一个带 tkinter 的解释器，例如：py -3 gui_app.py")
        else:
            print(f"无法创建窗口（{type(e).__name__}: {msg.splitlines()[0] if msg else ''}）")
        if log_path:
            print(f"详细信息已写入：{log_path}")
        return 2

    if selftest:
        app.root.withdraw()  # 后台校验：窗口不显示，绝不打扰正在工作的人
        app.root.update_idletasks()
        app.root.update()
        specs = platforms.all_specs()
        ok = len(app.panel_cards) == len(specs) and all(k in app.panel_cards for k in platforms.keys())
        print(f"UI-{'OK' if ok else 'BAD'} panels={len(specs)} cards={len(app.panel_cards)} "
              f"scale={app.scale:.1f} fields={sum(len(s.fields) for s in specs)}")
        hist_ok = (hasattr(app, "log") and hasattr(app, "timeline_links")
                   and app.log.index("end-1c") != "1.0")
        hist_end = app.log.index("end-1c")
        print(f"HIST-{'OK' if hist_ok else 'BAD'} end={hist_end}")
        try:
            from .quota import QuotaDashboard
            dash = QuotaDashboard(app, autorun=False)
            dash.win.withdraw()
            app.root.update_idletasks()
            dash_ok = len(dash.rows) == len(specs)
            print(f"DASH-{'OK' if dash_ok else 'BAD'} rows={len(dash.rows)}")
            dash.close()
        except Exception as exc:
            dash_ok = False
            print(f"DASH-BAD {type(exc).__name__}: {exc}")
        app.root.destroy()
        return 0 if (ok and dash_ok and hist_ok) else 3

    app.root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
