"""账号管理窗口：集中展示所有平台的账号，抓取/勾选/删除。

这是一个一等入口（主界面「账号管理」按钮打开），不再把账号藏在各平台设置里。
- 批量平台（runner）：账号来自 config 的 accounts 元数据 + 加密快照库。
- 豆包（native）：账号来自 config 的 accounts（Profile 名列表）。
- 单账号平台：显示"当前登录"一行，说明可升级为多账号的方式。

本模块只做展示与交互；凭证读写统一走 core.accounts / services.settings。
"""
import time
import tkinter as tk
from tkinter import messagebox, ttk

from .. import platforms
from ..core import accounts as account_store
from ..core import config
from ..core.models import LoginState
from ..services import settings
from . import fx
from .theme import COLORS


class AccountsManager:
    def __init__(self, app):
        self.app = app
        self.win = tk.Toplevel(app.root)
        self.win.title("账号管理")
        self.win.configure(bg=COLORS["bg"])
        self.win.transient(app.root)
        self.win.minsize(app.P(760), app.P(560))
        self._center(app.P(920), app.P(680))
        self.alive = True
        self.fx = fx.FxEngine(self.win)
        self.platform_var = tk.StringVar()
        self._full_msgs = {}
        self._tip = None
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self._build_styles()
        self._build_layout()
        self._reload()

    # ------------------------------------------------------------ 基础
    def _center(self, w, h):
        self.win.update_idletasks()
        sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
        self.win.geometry(f"{min(w, sw - self.app.P(24))}x{min(h, sh - self.app.P(64))}+"
                          f"{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 2)}")

    def _build_styles(self):
        style = ttk.Style(self.win)
        style.configure("Acc.Treeview", background=COLORS["card"], foreground=COLORS["text"],
                        fieldbackground=COLORS["card"], font=self.app.font(9), rowheight=self.app.P(30),
                        borderwidth=0)
        style.configure("Acc.Treeview.Heading", background=COLORS["bg_soft"],
                        foreground=COLORS["muted"], font=self.app.font(9, True), relief="flat")
        style.map("Acc.Treeview", background=[("selected", COLORS["selection"])],
                  foreground=[("selected", COLORS["text"])])
        style.configure("TCombobox", fieldbackground=COLORS["card"], background=COLORS["card"],
                        foreground=COLORS["text"], arrowcolor=COLORS["muted"],
                        bordercolor=COLORS["border"])

    def _build_layout(self):
        head = tk.Frame(self.win, bg=COLORS["bg"])
        head.pack(fill="x", padx=self.app.P(20), pady=(self.app.P(18), 0))
        tk.Label(head, text="账号管理", font=self.app.font(14, True), bg=COLORS["bg"],
                 fg=COLORS["text"], anchor="w").pack(fill="x")
        tk.Label(head, text="逐个账号在客户端登录后点「抓取当前账号」，凭证加密保存在本机；签到时从快照读取，不依赖客户端当前登录。",
                 font=self.app.font(9), bg=COLORS["bg"], fg=COLORS["muted"],
                 anchor="w", justify="left", wraplength=self.app.P(820)).pack(fill="x", pady=(self.app.P(4), 0))

        # 平台选择 + 操作按钮
        bar = tk.Frame(self.win, bg=COLORS["bg"])
        bar.pack(fill="x", padx=self.app.P(20), pady=(self.app.P(14), 0))
        tk.Label(bar, text="平台", font=self.app.font(9), bg=COLORS["bg"],
                 fg=COLORS["muted"]).pack(side="left")
        values = [s.label for s in platforms.all_specs()]
        combo = ttk.Combobox(bar, textvariable=self.platform_var, values=values,
                             state="readonly", font=self.app.font(9), width=16)
        combo.pack(side="left", padx=(self.app.P(8), 0))
        combo.bind("<<ComboboxSelected>>", lambda _e: self._reload())
        self._app_button(bar, "抓取当前账号", self._capture, primary=True).pack(side="right")
        self._app_button(bar, "刷新", self._reload, primary=False).pack(side="right", padx=(0, self.app.P(8)))

        # 账号表格
        wrap = tk.Frame(self.win, bg=COLORS["card"], highlightthickness=1,
                        highlightbackground=COLORS["border"])
        wrap.pack(fill="both", expand=True, padx=self.app.P(20), pady=(self.app.P(12), 0))
        cols = ("state", "user", "account", "signin", "from", "saved")
        self.tree = ttk.Treeview(wrap, columns=cols, show="headings", style="Acc.Treeview")
        for col, text, width in (("state", "参与", 50), ("user", "用户名", 130),
                                 ("account", "账号标识", 170), ("signin", "今日签到", 210),
                                 ("from", "来源", 80), ("saved", "抓取时间", 150)):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=self.app.P(width), anchor="w")
        self.tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        sb.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.bind("<Button-1>", self._on_click)
        self.tree.bind("<Motion>", self._on_hover)
        self.tree.bind("<Leave>", lambda _e: self._hide_tip())

        foot = tk.Frame(self.win, bg=COLORS["bg"])
        foot.pack(fill="x", padx=self.app.P(20), pady=self.app.P(12))
        self.hint = tk.Label(foot, text="", font=self.app.font(9), bg=COLORS["bg"],
                             fg=COLORS["muted"], anchor="w", justify="left")
        self.hint.pack(side="left", fill="x", expand=True)
        self._app_button(foot, "删除选中账号", self._remove, primary=False).pack(side="right")

    def _app_button(self, parent, text, command, primary=True):
        from .app import SignInApp
        return SignInApp._button(self.app, parent, text, command, primary)

    # ------------------------------------------------------------ 数据
    def _current_spec(self):
        label = self.platform_var.get()
        for spec in platforms.all_specs():
            if spec.label == label:
                return spec
        return platforms.all_specs()[0] if platforms.all_specs() else None

    def _display_name(self, spec, item: dict) -> str:
        """真实用户名：豆包读客户端 Profile 昵称，其它平台抓取时已存 label。"""
        aid = str(item.get("id") or "")
        label = str(item.get("label") or "").strip()
        if spec.key == "doubao":
            # 豆包 native：id 就是 Profile 名，_account_name_of 读 Preferences 里的昵称
            try:
                from ..platforms import doubao
                real = doubao._account_name_of(aid)
                if real and real != aid:
                    return real
            except Exception:
                pass
            return label or aid
        return label or aid or "未命名账号"

    @staticmethod
    def _short_msg(msg: str) -> str:
        """长消息压缩成人话摘要，全文仍保留在 tooltip。"""
        if not msg:
            return ""
        import re
        s = msg.strip()
        # SSL / 网络抖动：提取成"网络波动"，不把一长串异常关键字塞进表格
        if "URLError" in s or "UNEXPECTED_EOF" in s or "SSLError" in s or "timed out" in s.lower():
            return "网络波动，稍后重试即可"
        m = re.search(r"code=(\d+)", s)
        code = f"code={m.group(1)} " if m else ""
        # 有 message= 时取它后面的说明（往往才是重点，如"当前设备今日已签到"），
        # 否则取第一句；并去掉已单独提取的 code 段避免重复。
        if "message=" in s:
            head = s.split("message=", 1)[1].strip()
        else:
            head = re.split(r"[。；]", s, maxsplit=1)[0].strip()
        head = re.sub(r"code=\d+", "", head).strip(" ：:")
        if len(head) > 22:
            head = head[:20] + "…"
        return (code + head).strip()

    def _signin_status(self, spec, user: str, aid: str) -> str:
        """该账号今日签到情况：从汇总结果的 detail.accounts 按账号名/标识取。

        表格里显示人话摘要，完整消息存 self._full_msgs 供悬停 tooltip 展示。
        """
        if not hasattr(self, "_full_msgs"):
            self._full_msgs = {}
        result = (self.app.results or {}).get(spec.key)
        if result is None:
            self._full_msgs[(spec.key, user, aid)] = ""
            return "○ 今天还没签"
        detail = getattr(result, "detail", None) or {}
        accounts = detail.get("accounts") or {}
        # 豆包/聚合结果按真实用户名索引；runner 也可能按 id 或 label 索引，逐个匹配
        entry = accounts.get(user) or accounts.get(aid) or accounts.get(
            next((k for k in accounts if user and (user in k or k in user)), ""), None)
        if entry:
            from ..core.models import STATUS_CN
            status = str(entry.get("status") or "")
            text = STATUS_CN.get(status, status)
            msg = str(entry.get("message") or "").strip()
            self._full_msgs[(spec.key, user, aid)] = msg
            short = self._short_msg(msg)
            return f"● {text}" + (f" · {short}" if short else "")
        # 没找到按账号的明细：退回平台整体状态（单账号情况）
        try:
            from ..core.models import STATUS_CN
            text = STATUS_CN.get(result.status.value, result.status.value)
            self._full_msgs[(spec.key, user, aid)] = str(getattr(result, "message", "") or "")
            return "● " + text
        except Exception:
            return "○ 状态未知"

    def _reload(self, *_):
        spec = self._current_spec()
        if spec is None:
            return
        if not self.platform_var.get():
            self.platform_var.set(spec.label)
        for item in self.tree.get_children():
            self.tree.delete(item)
        self._rows = {}

        mode = spec.batch_mode
        if mode in ("runner", "native"):
            items = settings.platform_accounts(self.app.cfg, spec.key)
            # 豆包 native：accounts 是 Profile 名字符串列表，转成统一的 dict 展示
            if mode == "native" and not items:
                raw = ((self.app.cfg.get(spec.key) or {}).get("accounts") or [])
                items = [{"id": str(x), "label": str(x), "source": "client",
                          "enabled": True, "fetched_at": "本机 Profile"}
                         for x in raw if isinstance(x, str) and str(x).strip()]
            for item in items:
                aid = str(item.get("id") or "")
                enabled = bool(item.get("enabled", True))
                user = self._display_name(spec, item)
                account = aid
                source = str(item.get("source") or "client")
                saved = str(item.get("fetched_at") or "—")
                if mode == "runner" and not account_store.load_credential(spec.key, aid):
                    account += "（无快照）"
                signin = self._signin_status(spec, user, aid)
                iid = self.tree.insert("", "end", values=(
                    "☑" if enabled else "☐", user, account, signin, source, saved))
                self._rows[iid] = (spec.key, aid)
            self.hint.configure(text=(
                f"{spec.label}：共 {len(items)} 个账号。第一列切换是否参与；"
                "「今日签到」来自今天执行记录，签到后点「刷新」更新。"))
        else:
            # 单账号平台：显示当前登录态，提示可升级方式
            state = None
            if callable(spec.login_state):
                try:
                    state = spec.detect_login()
                except Exception:
                    state = None
            user = (str(state.account) if state and state.ok and state.account else "未登录")
            signin = self._signin_status(spec, user, "")
            iid = self.tree.insert("", "end", values=(
                "—", user, "(单账号模式)", signin, "client", "—"))
            self._rows[iid] = (spec.key, "")
            upgrade = (spec.add_account_hint or
                       "该平台暂为单账号模式。可在客户端逐个登录抓取后启用批量。")
            self.hint.configure(text=f"{spec.label}：{upgrade}")

    def _on_hover(self, event):
        """悬停在签到列显示完整消息（表格里只放摘要）。"""
        region = self.tree.identify("region", event.x, event.y)
        if region != "cell":
            self._hide_tip()
            return
        col = self.tree.identify_column(event.x)
        iid = self.tree.identify_row(event.y)
        if col != "#4" or not iid or iid not in self._rows:  # #4 = 今日签到
            self._hide_tip()
            return
        key, aid = self._rows[iid]
        values = self.tree.item(iid, "values")
        user = values[1] if len(values) > 1 else ""
        full = self._full_msgs.get((key, user, aid), "")
        if not full:
            self._hide_tip()
            return
        self._show_tip(full, event.x_root, event.y_root)

    def _show_tip(self, text: str, x: int, y: int) -> None:
        self._hide_tip()
        tip = tk.Toplevel(self.win)
        tip.wm_overrideredirect(True)
        tip.configure(bg=COLORS["card"])
        frame = tk.Frame(tip, bg=COLORS["card"], highlightthickness=1,
                         highlightbackground=COLORS["accent"])
        frame.pack(padx=1, pady=1)
        tk.Label(frame, text=text, font=self.app.font(9), bg=COLORS["card"],
                 fg=COLORS["text"], justify="left", wraplength=self.app.P(460)).pack(
            padx=self.app.P(8), pady=self.app.P(6))
        tip.update_idletasks()
        w, h = tip.winfo_width(), tip.winfo_height()
        tip.geometry(f"+{min(x + 16, self.win.winfo_screenwidth() - w - 8)}+"
                     f"{min(y + 18, self.win.winfo_screenheight() - h - 8)}")
        self._tip = tip

    def _hide_tip(self) -> None:
        if self._tip is not None:
            try:
                self._tip.destroy()
            except tk.TclError:
                pass
            self._tip = None

    def _on_click(self, event):
        """点第一列切换参与状态（runner/native 账号）。"""
        region = self.tree.identify("region", event.x, event.y)
        if region != "cell":
            return
        col = self.tree.identify_column(event.x)
        if col != "#1":
            return
        iid = self.tree.identify_row(event.y)
        if not iid or iid not in self._rows:
            return
        key, aid = self._rows[iid]
        if not aid:
            return
        spec = platforms.get(key)
        if spec.batch_mode == "native":
            return  # 豆包在它自己的设置面板管理 Profile，这里只读展示
        items = settings.platform_accounts(self.app.cfg, key)
        for item in items:
            if str(item.get("id")) == aid:
                item["enabled"] = not bool(item.get("enabled", True))
                break
        settings.save_config(self.app.path, settings.set_platform_accounts(self.app.cfg, key, items))
        self.app.cfg = config.load(self.app.path)
        self._reload()

    def _capture(self):
        if self.app._selftest:
            return
        spec = self._current_spec()
        if spec is None:
            return
        if spec.batch_mode == "native":
            messagebox.showinfo("豆包多账号",
                                "豆包在它自己的「设置」面板里管理 Profile 账号，请到那里添加。")
            return
        if not callable(spec.capture_credential):
            messagebox.showinfo("单账号平台",
                                spec.add_account_hint or "该平台暂不支持抓取多份凭证。")
            return
        try:
            state = spec.capture_credential()
        except Exception as e:
            messagebox.showerror("抓取失败", f"{type(e).__name__}: {e}")
            return
        if not isinstance(state, LoginState) or not state.ok or not state.data:
            messagebox.showwarning(
                "没读到登录凭证",
                (state.message if isinstance(state, LoginState) else "抓取失败") +
                "\n请先在对应客户端登录一个账号，再点抓取。")
            return
        cred = dict(state.data)
        seed = (str(cred.get("account_id") or cred.get("uid") or "") or
                str(cred.get("token") or ""))
        aid = account_store.new_id(spec.key, seed=seed)
        label_fn = getattr(spec, "account_label", None)
        label = label_fn(cred) if callable(label_fn) else (state.account or aid)
        account_store.save_credential(spec.key, aid, cred)
        items = settings.platform_accounts(self.app.cfg, spec.key)
        if not any(str(it.get("id")) == aid for it in items):
            items.append(account_store.to_config(account_store.AccountRef(
                id=aid, label=label, source="client",
                fetched_at=time.strftime("%Y-%m-%d %H:%M:%S"))))
        settings.save_config(self.app.path, settings.set_platform_accounts(self.app.cfg, spec.key, items))
        self.app.cfg = config.load(self.app.path)
        self.app.login_cache.clear()
        self._reload()
        self.app._log(f"已抓取账号「{label}」到 {spec.label}", "ok")
        if spec.add_account_hint:
            messagebox.showinfo("继续添加", spec.add_account_hint)

    def _remove(self):
        if self.app._selftest:
            return
        selected = self.tree.selection()
        if not selected:
            messagebox.showinfo("没选中", "先在列表里点选一个账号，再删除。")
            return
        key, aid = self._rows.get(selected[0], ("", ""))
        if not aid:
            messagebox.showinfo("无法删除", "单账号模式没有可删除的快照。")
            return
        if platforms.get(key).batch_mode == "native":
            messagebox.showinfo("豆包多账号",
                                "豆包 Profile 账号请在它的「设置」面板里管理，这里不删除。")
            return
        if not messagebox.askyesno("删除账号", f"移除账号快照 {aid}？不会动客户端数据。"):
            return
        items = [it for it in settings.platform_accounts(self.app.cfg, key)
                 if str(it.get("id")) != aid]
        account_store.delete_credential(key, aid)
        settings.save_config(self.app.path, settings.set_platform_accounts(self.app.cfg, key, items))
        self.app.cfg = config.load(self.app.path)
        self._reload()
        self.app._log("已移除账号快照", "muted")

    def close(self):
        self.alive = False
        self._hide_tip()
        self.win.destroy()
