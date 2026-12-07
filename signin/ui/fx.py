"""界面动效引擎：一个 after() 心跳驱动全窗口效果（≈30fps）。

tkinter 没有合成器，动效全靠逐帧改控件属性（颜色/坐标）。三条纪律：
- 每个窗口一个引擎、一个心跳循环；没有活动效果时不排帧，不空转占 CPU；
- 每帧只改颜色/坐标，不触发几何重排；
- 控件销毁引发的 TclError 一律吞掉并注销对应任务，关窗口动画绝不报错。

时钟经 `clock` 注入，纯逻辑（脉冲波形、过渡插值、互斥 key）可以在无显示
环境单测（tests.test_ui_fx 用 FakeRoot/FakeWidget 驱动真引擎）。
"""
import itertools
import sys
import time
import tkinter as tk

from . import theme

SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
DOT_FRAMES = ("●", "● ●", "● ● ●", "● ●")

# WM_GETOBJECT 拦截的句柄登记：{hwnd: (回调, 原过程)}。模块级持有引用防 GC。
_uia_guarded: dict = {}


def disable_uia_for(window) -> bool:
    """给顶层窗口挂 WM_GETOBJECT 拦截，谢绝无障碍(UIA/MSAA)客户端轮询。

    背景：读屏类软件与「能读屏幕」的 AI 桌面助手会持续扫描可见窗口的无障碍树。
    Tk 每次被询问都要现场重建整棵树，实测窗口可见时吃掉 30-60% CPU
    （控件越多越贵，最小化即 0）。本界面无读屏需求，默认直接拒绝查询，
    客户端就会跳过本窗口。确需读屏时在 config.json 设 "ui": {"accessible": true}。
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        WM_GETOBJECT = 0x003D
        GWL_WNDPROC = -4
        c_ssize_t = ctypes.c_ssize_t

        user32.GetWindowLongPtrW.restype = c_ssize_t
        user32.GetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int)
        user32.SetWindowLongPtrW.restype = c_ssize_t
        user32.SetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int, c_ssize_t)
        user32.CallWindowProcW.restype = c_ssize_t
        user32.CallWindowProcW.argtypes = (c_ssize_t, wintypes.HWND, wintypes.UINT,
                                           wintypes.WPARAM, wintypes.LPARAM)

        proto = ctypes.WINFUNCTYPE(c_ssize_t, wintypes.HWND, wintypes.UINT,
                                   wintypes.WPARAM, wintypes.LPARAM)
        old_holder = [0]

        def proc(hwnd, msg, wp, lp):
            if msg == WM_GETOBJECT:
                return 0  # 拒绝提供无障碍对象
            return user32.CallWindowProcW(old_holder[0], hwnd, msg, wp, lp)

        cb = proto(proc)
        hwnd = user32.GetParent(window.winfo_id()) or window.winfo_id()
        old = user32.GetWindowLongPtrW(hwnd, GWL_WNDPROC)
        if not old:
            return False
        old_holder[0] = old
        user32.SetWindowLongPtrW(hwnd, GWL_WNDPROC, ctypes.cast(cb, ctypes.c_void_p).value)
        _uia_guarded[hwnd] = (cb, old)

        # UIA 客户端也会绕过顶层直接轮询子窗口（Tk 的每个控件都是一个 TkChild
        # 窗口，都会应答 WM_GETOBJECT），把每个子窗口挂上独立钩子。
        def make_child_proc(old_child):
            def child_proc(ch, msg, wp, lp):
                if msg == WM_GETOBJECT:
                    return 0
                return user32.CallWindowProcW(old_child, ch, msg, wp, lp)
            return child_proc

        enum_proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def on_child(child, _lp):
            old_child = user32.GetWindowLongPtrW(child, GWL_WNDPROC)
            if not old_child:
                return True
            cb_child = proto(make_child_proc(old_child))
            user32.SetWindowLongPtrW(child, GWL_WNDPROC,
                                     ctypes.cast(cb_child, ctypes.c_void_p).value)
            _uia_guarded[child] = (cb_child, old_child)
            return True

        cb_enum = enum_proto(on_child)
        _uia_guarded["enum"] = cb_enum  # 枚举期间保活
        user32.EnumChildWindows.argtypes = (wintypes.HWND, enum_proto, wintypes.LPARAM)
        try:
            user32.EnumChildWindows(hwnd, cb_enum, 0)
        except Exception:
            pass
        return True
    except Exception:
        return False  # 平台不支持 / 结构变化：宁可少省电也不能影响功能


class FxEngine:
    TICK_MS = 40  # 25fps：颜色/缓动足够顺滑，比 30fps 省一半空转重绘

    def __init__(self, root, clock=None):
        self.root = root
        self._clock = clock or time.monotonic
        self._jobs = []
        self._keyed: dict = {}
        self._keys = itertools.count(1)
        self._alive = True
        self._scheduled = False

    # ------------------------------------------------------------ 心跳
    def add(self, job, key=None):
        """注册每帧回调 job(t)->bool；返回 False 或抛 TclError 即注销。

        同 key 互斥：后注册的顶掉先注册的（例如同一控件先后的过渡动画）。
        """
        if not self._alive:
            return None
        if key is not None and key in self._keyed:
            self._jobs.remove(self._keyed[key])
        if key is not None:
            self._keyed[key] = job
        self._jobs.append(job)
        self._schedule()
        return job

    def cancel(self, key) -> None:
        job = self._keyed.pop(key, None)
        if job is not None and job in self._jobs:
            self._jobs.remove(job)

    def stop(self) -> None:
        self._alive = False
        self._jobs = []
        self._keyed = {}

    def _schedule(self) -> None:
        if self._scheduled or not self._alive:
            return
        try:
            self.root.after(self.TICK_MS, self._tick)
            self._scheduled = True
        except tk.TclError:
            self._alive = False

    def _tick(self) -> None:
        if not self._alive:
            return
        self._scheduled = False
        t = self._clock()
        still = []
        for job in self._jobs:
            try:
                keep = bool(job(t))
            except tk.TclError:
                keep = False          # 控件已销毁：静默退场
            except Exception:
                keep = False          # 单个效果出错不能拖死整个心跳
            if keep:
                still.append(job)
        self._jobs = still
        self._keyed = {k: j for k, j in self._keyed.items() if j in still}
        if self._jobs:
            self._schedule()

    # ------------------------------------------------------------ 属性
    @staticmethod
    def _set(widget, attr: str, value) -> None:
        if attr == "border":  # Frame 的发光边框
            widget.configure(highlightbackground=value)
        else:
            widget.configure(**{attr: value})

    @staticmethod
    def _dead(widget) -> bool:
        """控件已销毁（去重后写不出去，销毁要主动探测）。"""
        try:
            return not widget.winfo_exists()
        except tk.TclError:
            return True

    # ------------------------------------------------------------ 效果
    def pulse(self, widget, attr: str, c1: str, c2: str,
              period: float = 1.8, pause: float = 0.25, key=None):
        """呼吸：在 c1/c2 之间平滑往复。

        帧内去重：颜色量化到 1/32 步进，波形慢、多数帧算出的颜色相同，
        不写控件就没有重绘——这是「不卡」的关键。
        """
        last = [None]

        def job(t):
            if self._dead(widget):
                return False
            v = theme.wave(t, period, pause)
            color = theme.mix(c1, c2, round(v * 32) / 32)
            if color != last[0]:
                last[0] = color
                self._set(widget, attr, color)
            return True
        return self.add(job, key)

    def transition(self, widget, attr: str, c_from: str, c_to: str,
                   ms: int = 160, key=None):
        """一次性过渡：ms 毫秒内从 c_from 渐变到 c_to。"""
        start = [None]

        def job(t):
            if start[0] is None:
                start[0] = t
            k = (t - start[0]) * 1000.0 / max(1, ms)
            if k >= 1.0:
                self._set(widget, attr, c_to)
                return False
            self._set(widget, attr, theme.mix(c_from, c_to, k * k * (3 - 2 * k)))
            return True
        return self.add(job, key or next(self._keys))

    def spinner(self, label, base: str = "", fg: str | None = None, key=None):
        """旋转字符指示器：⠋⠙⠹… 挂在文案尾部（字符变了才写控件）。"""
        if fg is not None:
            label.configure(fg=fg)
        step = 0.09
        last = [-1]

        def job(t):
            idx = int(t / step) % len(SPINNER_FRAMES)
            if idx == last[0]:
                return True
            last[0] = idx
            label.configure(text=f"{base} {SPINNER_FRAMES[idx]}")
            return True
        return self.add(job, key or next(self._keys))

    def dots(self, label, base: str, fg: str | None = None, key=None):
        """执行中指示：● → ● ● → ● ● ● 循环（字符变了才写控件）。"""
        if fg is not None:
            label.configure(fg=fg)
        step = 0.28
        last = [-1]

        def job(t):
            idx = int(t / step) % len(DOT_FRAMES)
            if idx == last[0]:
                return True
            last[0] = idx
            label.configure(text=f"{base}{DOT_FRAMES[idx]}")
            return True
        return self.add(job, key or next(self._keys))

    def sweep(self, canvas, item, x0: float, x1: float,
              y0: float, y1: float, period: float = 3.4, key=None):
        """扫光：canvas 矩形 item 在 x0..x1 间单向循环移动。

        位置取整到像素，没跨像素就不动——扫光速度慢时大量帧被跳过。
        """
        last = [None]

        def job(t):
            u = theme.loop(t, period)
            cx = int(x0 + (x1 - x0) * u)
            if cx == last[0]:
                return True
            last[0] = cx
            half = max(2.0, (y1 - y0) * 2.5)
            canvas.coords(item, cx - half, y0, cx + half, y1)
            return True
        return self.add(job, key or next(self._keys))

    def fade_in(self, window, ms: int = 320, rise: int = 0, key=None):
        """窗口渐显（可选同时上滑 rise 像素）——现代软件的进入感。

        alpha 步进放粗（10 档）：每改一次 -alpha Windows 都要整窗重新合成，
        步子太密反而卡。
        """
        try:
            window.attributes("-alpha", 0.0)
            y0 = None
            if rise:
                geo = window.geometry()  # "WxH+X+Y"
                parts = geo.split("+")
                y0 = int(parts[2])
        except tk.TclError:
            return None  # 平台不支持透明度：直接显示
        steps = 10
        start = [None]

        def job(t):
            if start[0] is None:
                start[0] = t
            k = (t - start[0]) * 1000.0 / max(1, ms)
            if k >= 1.0:
                window.attributes("-alpha", 1.0)
                if rise and y0 is not None:
                    try:
                        parts = window.geometry().split("+")
                        window.geometry(f"+{parts[1]}+{y0}")
                    except tk.TclError:
                        pass
                return False
            k = k * k * (3 - 2 * k)
            alpha = 0.1 + 0.9 * k
            window.attributes("-alpha", round(alpha * steps) / steps)
            if rise and y0 is not None:
                try:
                    parts = window.geometry().split("+")
                    window.geometry(f"+{parts[1]}+{int(y0 + rise * (1 - k))}")
                except tk.TclError:
                    pass
            return True
        return self.add(job, key or next(self._keys))
