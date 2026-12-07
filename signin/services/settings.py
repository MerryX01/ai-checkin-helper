"""界面/命令行与配置之间的纯逻辑：表单映射、校验、命令拼装。

全部由平台注册表驱动：加一个平台不需要改这里。
"""
import copy
import json
import os
import re
from pathlib import Path

from .. import apps, platforms
from ..core import config
from ..core.models import LABELS

DEFAULT_TIME = config.DEFAULT_TIME
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


# ------------------------------------------------------------------ 表单
def form_from_config(cfg: dict) -> dict:
    """config.json -> 界面表单（值全部转成可直接绑定控件的类型）。"""
    form: dict = {"enabled": {}}
    for spec in platforms.all_specs():
        section = cfg.get(spec.key) or {}
        form["enabled"][spec.key] = bool(section.get("enabled"))
        values = {}
        for fld in spec.fields:
            raw = section.get(fld.key, fld.default)
            if fld.kind == "bool":
                values[fld.key] = bool(raw)
            elif fld.kind == "int":
                try:
                    values[fld.key] = int(raw or 0)
                except (TypeError, ValueError):
                    values[fld.key] = int(fld.default or 0)
            else:
                values[fld.key] = "" if raw is None else str(raw)
        # 只读状态：点击坐标是否已校准（不写回配置）
        values["gui_click_ready"] = bool(section.get("gui_click"))
        form[spec.key] = values
    return form


def apply_form(existing: dict, form: dict) -> dict:
    """表单 -> 新配置。只改平台段，notify/runtime/gui_click 等其它键原样保留。"""
    out = copy.deepcopy(existing or config.DEFAULTS)
    for spec in platforms.all_specs():
        out.setdefault(spec.key, {})
        section = out[spec.key]
        # 多账号 accounts / 定时 schedule 是表单之外的段，回写时必须原样保留
        preserved = {k: copy.deepcopy(section[k]) for k in ("accounts", "schedule", "gui_click")
                     if k in section}
        section["enabled"] = bool((form.get("enabled") or {}).get(spec.key))
        src = form.get(spec.key) or {}
        for fld in spec.fields:
            if fld.kind == "bool":
                section[fld.key] = bool(src.get(fld.key, fld.default))
            elif fld.kind == "int":
                try:
                    section[fld.key] = max(0, int(src.get(fld.key) or 0))
                except (TypeError, ValueError):
                    section[fld.key] = int(fld.default or 0)
            else:
                text = str(src.get(fld.key) or "").strip()
                if not text:
                    text = str(fld.default or "")
                if fld.key.endswith("_url"):
                    text = text.rstrip("/")
                section[fld.key] = text
        for key, value in preserved.items():
            section[key] = value
    return out


# ------------------------------------------------------------------ 多账号
def platform_accounts(cfg: dict, platform: str) -> list[dict]:
    """读某平台已保存的账号元数据列表（不含凭证）。"""
    raw = ((cfg or {}).get(platform) or {}).get("accounts") or []
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def set_platform_accounts(cfg: dict, platform: str, items: list[dict]) -> dict:
    """写某平台的账号元数据列表（只改这一项，返回新配置，不改原对象）。"""
    out = copy.deepcopy(cfg or {})
    out.setdefault(platform, {})["accounts"] = list(items or [])
    return out


def enabled_platforms(form: dict) -> list[str]:
    return [p for p in platforms.keys() if (form.get("enabled") or {}).get(p)]


def toggle_platform(form: dict, key: str) -> bool:
    """单独切换一个平台的勾选状态；返回切换后的值。"""
    enabled = form.setdefault("enabled", {})
    enabled[key] = not bool(enabled.get(key))
    return enabled[key]


# ------------------------------------------------------------------ 校验
def validate_time(text: str) -> bool:
    """每日执行时间必须是 HH:MM（00:00–23:59）。"""
    return bool(_TIME_RE.match((text or "").strip()))


def platform_problems(spec, section: dict) -> list[str]:
    """某个平台自己的问题清单（读表单或读配置都适用）。"""
    return spec.problems(section)


def problems(form: dict) -> list[tuple[str, str]]:
    """返回 [(平台名或 '*', 人话说明)]；空列表表示可以放心跑。"""
    names = enabled_platforms(form)
    if not names:
        return [("*", "还没有勾选任何平台，点一下左侧平台名即可勾选")]
    out: list[tuple[str, str]] = []
    for spec in platforms.all_specs():
        if not form.get("enabled", {}).get(spec.key):
            continue
        section = form.get(spec.key) or {}
        for text in spec.problems(section):
            out.append((spec.key, f"{sp_label(spec.key)}：{text}"))
    return out


def sp_label(key: str) -> str:
    return LABELS.get(key, key)


def ready(form: dict, key: str) -> bool:
    """该平台勾选且没有待补项。"""
    spec = platforms.get(key)
    return bool(form.get("enabled", {}).get(key)) and not spec.problems(form.get(key) or {})


def credential_text(value: str) -> str:
    """凭证状态展示：只给打码后的形态，不回显全文。"""
    value = (value or "").strip()
    if not value:
        return "未填写"
    return f"已填写（{config.redact(value)}）"


def login_urls() -> dict[str, str]:
    return {spec.key: spec.login_url for spec in platforms.all_specs() if spec.login_url}


LOGIN_URLS = login_urls()


# ------------------------------------------------------------------ 每平台定时设置
def schedule_of(cfg: dict, platform: str) -> dict:
    """读某平台的定时设置；缺失时返回默认值副本（不改动 cfg）。"""
    raw = ((cfg or {}).get(platform) or {}).get("schedule") or {}
    out = dict(config.SCHEDULE_DEFAULTS)
    out["enabled"] = bool(raw.get("enabled"))
    time_text = str(raw.get("time") or "").strip()
    out["time"] = time_text if validate_time(time_text) else config.DEFAULT_TIME
    return out


def set_schedule(cfg: dict, platform: str, enabled: bool, time_text: str) -> dict:
    """写某平台的定时设置（只改这一项，返回新配置，不改原对象）。"""
    out = copy.deepcopy(cfg or {})
    section = out.setdefault(platform, {})
    section["schedule"] = {
        "enabled": bool(enabled),
        "time": (time_text or "").strip() if validate_time(time_text) else config.DEFAULT_TIME,
    }
    return out


# ------------------------------------------------------------------ 读写
def save_config(path: str, cfg: dict) -> str:
    """写 config.json（丢掉内部键 _path），返回写入路径。"""
    data = {k: v for k, v in (cfg or {}).items() if not k.startswith("_")}
    path = str(path)
    parent = os.path.dirname(os.path.abspath(path))
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return path


# ------------------------------------------------------------------ 定时任务
TASK_NAME = "SignInDailyCheckin"
# 每个平台单独一条 Windows 计划任务：SignInDailyCheckin_<平台 key>。
# 这样每个 agent 能设自己的时间，互不干扰；没有勾选的平台根本不会建任务。
TASK_PREFIX = TASK_NAME + "_"


def task_name(platform: str) -> str:
    """平台对应的计划任务名。"""
    return TASK_PREFIX + str(platform).strip()


def _frozen_exe() -> str:
    """打包成 exe 时 exe 自己就是入口；源码运行返回空串。"""
    import sys
    return sys.executable if getattr(sys, "frozen", False) else ""


def task_command(root: str, time_text: str, platform: str) -> list[str]:
    """构造「给某个平台注册/更新每日定时任务」的命令。

    打包成 exe 后没有 scripts 目录，必须直接用 schtasks 登记 exe 自己，
    否则界面点「设置」必然失败（脚本不存在）。
    """
    if not str(platform).strip():
        raise ValueError("定时任务必须指定平台")
    name = task_name(platform)
    exe = _frozen_exe()
    if exe:
        # 每条任务只跑这一个平台：--only <key>；--no-notify 避免无人值守时推送
        # --source scheduled：界面「执行记录」据此把这次执行标成定时任务
        action = f'"{exe}" run --only {platform} --no-notify --source scheduled'
        return ["schtasks", "/Create", "/SC", "DAILY", "/ST", (time_text or "").strip(),
                "/TN", name, "/TR", action, "/F"]
    script = str(Path(root) / "scripts" / "install_task.ps1")
    return ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", script, "-Time", (time_text or "").strip(), "-Platform", platform]


def remove_task_command(root: str, platform: str) -> list[str]:
    """构造「删除某个平台的每日定时任务」的命令。"""
    if not str(platform).strip():
        raise ValueError("取消定时任务必须指定平台")
    name = task_name(platform)
    exe = _frozen_exe()
    if exe:
        return ["schtasks", "/Delete", "/TN", name, "/F"]
    script = str(Path(root) / "scripts" / "install_task.ps1")
    return ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", script, "-Remove", "-Platform", platform]


class TaskInfo:
    """计划任务的状态快照（界面据此渲染「已挂载 / 未挂载」徽章）。"""

    def __init__(self, registered: bool = False, next_run: str = "", last_run: str = "",
                 last_result: str = "", time_text: str = "", error: str = ""):
        self.registered = registered
        self.next_run = next_run          # 下次运行时间（原文）
        self.last_run = last_run          # 上次运行时间
        self.last_result = last_result    # 上次结果码（0 = 成功）
        self.time_text = time_text        # 任务登记的执行时刻 HH:MM
        self.error = error                # 查询失败时的原因
        self.action = ""                  # 任务动作（要运行什么）
        self.status = ""                  # 任务状态（准备就绪 / 运行中）
        self.stale = False                # 动作里的程序路径已不存在（项目被移动/改名）

    @property
    def ok(self) -> bool:
        """任务存在且登记成功。"""
        return self.registered and not self.error

    @property
    def last_succeeded(self) -> bool:
        return self.registered and str(self.last_result).strip() in ("0", "0x0")

    def status_text(self) -> str:
        """给界面用的一句话状态。"""
        if self.error:
            return f"查询失败：{self.error}"
        if not self.registered:
            return "未挂载"
        if self.stale:
            return "已挂载但程序路径失效（项目被移动过）：点「设置定时任务」重建"
        if self.next_run:
            return f"已挂载 · 下次 {self.next_run}"
        return "已挂载"


_ACTION_PATH_RE = re.compile(r'"([^"]+\.(?:exe|vbs|ps1|bat|cmd))"|([A-Za-z]:\\[^\s"]+\.(?:exe|vbs|ps1|bat|cmd))',
                             re.IGNORECASE)


def action_program(action: str) -> str:
    """从计划任务的「要运行的任务」里取出被调用的程序/脚本路径（取不到返回空串）。"""
    text = str(action or "")
    m = _ACTION_PATH_RE.search(text)
    if not m:
        return ""
    return (m.group(1) or m.group(2) or "").strip()


def action_is_stale(action: str) -> bool:
    """任务动作指向的程序已经不存在（典型原因：把项目文件夹挪了位置）。"""
    path = action_program(action)
    return bool(path) and not Path(path).exists()


def _parse_schtasks(text: str) -> TaskInfo:
    """从 schtasks /FO LIST /V 的输出里抽出状态字段（兼容中英文系统）。"""
    info = TaskInfo(registered=True)
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if key in ("Next Run Time", "下次运行时间"):
            info.next_run = value
        elif key in ("Last Run Time", "上次运行时间"):
            info.last_run = value
        elif key in ("Last Result", "上次结果"):
            info.last_result = value
        elif key in ("Task To Run", "要运行的任务"):
            info.action = value
        elif key in ("Status", "状态"):
            info.status = value
    # 登记的执行时刻：下次运行时间自带 HH:MM（"2026/11/18 10:10:00"），直接取出来，
    # 不去解析「开始时间」那种中英文格式不一致的字段。
    m = re.search(r"(\d{1,2}):(\d{2})", info.next_run)
    if m:
        info.time_text = f"{int(m.group(1)):02d}:{m.group(2)}"
    return info


def _decode_console(raw) -> str:
    """计划任务输出在不同控制台代码页下编码不同（UTF-8 / GBK / OEM），逐个试。"""
    if not raw:
        return ""
    if isinstance(raw, str):        # 测试里直接喂文本
        return raw
    for enc in ("utf-8", "mbcs", "oem"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


def task_info(platform: str) -> TaskInfo:
    """查询某个平台的计划任务状态；任何异常都转成 TaskInfo(error=...)，不让界面崩。"""
    import subprocess
    if not str(platform).strip():
        return TaskInfo(error="未指定平台")
    try:
        # 不能写死编码：中文路径在同一台机器上也可能被 UTF-8 / GBK 两种代码页输出，
        # 硬解会让「签到助手.exe」变成乱码路径，进而误判成「路径失效」。
        out = subprocess.run(["schtasks", "/Query", "/TN", task_name(platform), "/FO", "LIST", "/V"],
                             capture_output=True, timeout=10)
    except Exception as e:
        return TaskInfo(error=f"{type(e).__name__}: {e}")
    # pythonw 下没有控制台，stdout/stderr 可能是 None，不能直接 splitlines
    text = _decode_console(out.stdout or b"") + _decode_console(out.stderr or b"")
    if out.returncode != 0:
        return TaskInfo(registered=False)
    info = _parse_schtasks(text)
    info.stale = action_is_stale(info.action)
    return info


def task_state(platform: str) -> str:
    """返回某平台计划任务状态的简短描述（Windows 用 schtasks 查询）。"""
    return task_info(platform).status_text()


def all_task_states(platforms: list[str]) -> dict[str, TaskInfo]:
    """批量查多个平台的任务状态（每个平台一次 schtasks，失败各自隔离）。"""
    return {p: task_info(p) for p in platforms}
