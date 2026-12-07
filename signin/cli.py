"""命令行入口：体检 / 执行 / 校准 / 注册定时任务 / 打开界面。"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from . import VERSION, apps, platforms
from .core import accounts as account_store
from .core import config, http, logging_setup, notify
from .core.models import LABELS, STATUS_CN, CheckinResult, LoginState, Status, pad
from .services import history, runner, quota as quota_service
from .services import settings as settings_mod

ROOT = Path(__file__).resolve().parent.parent


def build_client(cfg: dict) -> http.Client:
    return runner.build_client(cfg)


def run_all(cfg: dict, client=None, only=None, dry_run=False, log=None) -> list[CheckinResult]:
    return runner.run_all(cfg, client=client, only=only, dry_run=dry_run, log=log)


def summary(results: list[CheckinResult]) -> str:
    return runner.summary(results)


def exit_code(results: list[CheckinResult]) -> int:
    return runner.exit_code(results)


# ------------------------------------------------------------------ 体检
def _tkinter_ok() -> bool:
    """import tkinter 成功不代表能用：精简运行时缺 init.tcl 时要在建 Tcl 解释器时才报错。"""
    try:
        import tkinter
        tkinter.Tcl()
        return True
    except Exception:
        return False


def _python_info() -> str:
    info = f"Python {sys.version.split()[0]}（{sys.executable}）"
    info += "｜tkinter 可用" if _tkinter_ok() else "｜tkinter 不可用（界面需换 py -3 启动）"
    try:
        from . import gui as _gui
        _gui._require()
        info += "｜窗口点击可用（纯系统 API）"
    except Exception:
        info += "｜窗口点击不可用"
    return info


def cmd_check(cfg: dict, verbose: bool = False) -> int:
    print("配置体检（不发起任何网络请求）")
    print("-" * 60)
    print(f"工程目录：{ROOT}")
    print(f"配置文件：{cfg.get('_path')}")
    if verbose:
        print(_python_info())
    for spec in platforms.all_specs():
        section = cfg.get(spec.key) or {}
        enabled = "启用" if section.get("enabled") else "未启用"
        cred = spec.credential_field
        if cred:
            raw = str(section.get(cred.key) or "")
            if cred.kind == "path":
                shown = apps.resolve_doubao(raw) or "—（未找到客户端）"
            elif raw:
                shown = config.redact(raw)
            elif spec.login_state is not None:
                # 令牌是可选高级项：配置里空着不代表没登录，客户端能自动读就用客户端的
                state = spec.detect_login()
                shown = (f"已登录 {state.account}（自动读取）" if state.ok and state.account
                         else "已登录（凭证自动读取）" if state.ok else "—（缺凭证）")
            else:
                shown = "—（缺凭证）"
        elif spec.login_state is not None:
            state = spec.detect_login()
            if state.ok:
                shown = f"已登录 {state.account}" if state.account else "已登录（凭证自动读取）"
            else:
                shown = f"—（{state.message}）"
        else:
            shown = "—"
        issues = spec.problems(section) if section.get("enabled") else []
        tail = ("待补：" + "；".join(issues)) if issues else ""
        print(f"  {pad(spec.label, 12)} [{enabled}] {shown} {tail}".rstrip())

    n = cfg.get("notify") or {}
    print(f"  {pad('通知', 12)} [{'启用' if n.get('enabled') else '未启用'}] "
          f"type={n.get('type')} url={config.redact(n.get('url', '')) or '—'}")
    # 每个平台单独一条定时任务：逐个查状态列出来
    print(f"  {pad('定时任务', 12)}（每个平台独立）")
    stale: list[str] = []
    for spec in platforms.all_specs():
        try:
            info = settings_mod.task_info(spec.key)
            line = info.status_text()
            if info.stale:
                stale.append(spec.key)
        except Exception as e:
            line = f"查询失败：{type(e).__name__}"
        print(f"    {pad(spec.label, 12)} {line}")
    if stale:
        print("  ⚠ 有定时任务指向已经不存在的程序（多半是项目文件夹被移动过）：")
        print("     python run.py repair-tasks        一键按原时间重建")
        print("     （直接打开界面也会自动重建）")
    print("-" * 60)
    print("下一步：python run.py                  # 真正签到")
    print("        python run.py run --dry-run    # 只看会发哪些请求")
    print("        python run.py ui               # 打开图形界面")
    return 0


# ------------------------------------------------------------------ 执行
def cmd_run(cfg: dict, args) -> int:
    log = logging_setup.setup((cfg.get("runtime") or {}).get("log_dir", "logs"))
    only = [s.strip() for s in (args.only or "").split(",") if s.strip()] or None
    log.info("开始签到（dry_run=%s，only=%s）", args.dry_run, only or "全部")

    client = build_client(cfg)
    if not args.dry_run:
        for spec in platforms.all_specs():
            fn = getattr(spec, "recheck", None)
            if not callable(fn) or (only and spec.key not in only):
                continue
            try:
                found = fn(client) or []
                for item in found:
                    log.info("延迟复查：%s", item.line())
            except Exception as exc:
                log.info("延迟复查失败（%s）：%s", spec.label, exc)

    results = run_all(cfg, client=client, only=only, dry_run=args.dry_run, log=log)
    if not args.dry_run and results:
        try:
            history.append(results, source=getattr(args, "source", "manual"))
        except Exception as exc:
            log.info("写签到历史失败：%s", exc)
    text = summary(results)
    print()
    print(text)

    if not args.no_notify:
        n = cfg.get("notify") or {}
        if n.get("enabled"):
            failed = [r for r in results if r.status == Status.FAILED]
            title = f"签到结果｜失败 {len(failed)}" if failed else "签到结果｜全部完成"
            ok, msg = notify.send(n, title, text)
            log.info("推送：%s %s", "成功" if ok else "失败", msg)

    log.info("结束：退出码 %d", exit_code(results))
    return exit_code(results)


# ------------------------------------------------------------------ 额度看板
def cmd_quota(cfg: dict, args) -> int:
    only = [s.strip() for s in (getattr(args, "only", "") or "").split(",") if s.strip()] or None
    snapshots = quota_service.collect(cfg, only=only, results=history.today_results())
    print(quota_service.summary(snapshots))
    if getattr(args, "details", False):
        for snap in snapshots:
            print()
            print(f"## {snap.label}  {snap.message}")
            if snap.source:
                print(f"数据源：{snap.source}")
            for key, value in snap.details:
                print(f"  {pad(key, 12)} {value}")
    return 1 if any(s.status == Status.FAILED for s in snapshots) else 0


def cmd_recheck(cfg: dict, args) -> int:
    """复查「已受理未到账」的签到：只读任务面板，到账就补写历史。"""
    logging_setup.setup((cfg.get("runtime") or {}).get("log_dir", "logs"))
    only = [s.strip() for s in (args.only or "").split(",") if s.strip()] or None
    client = build_client(cfg)
    results: list = []
    for spec in platforms.all_specs():
        fn = getattr(spec, "recheck", None)
        if not callable(fn) or (only and spec.key not in only):
            continue
        try:
            results.extend(fn(client) or [])
        except Exception as exc:
            print(f"{spec.label} 复查失败：{type(exc).__name__}: {exc}")
    print(runner.summary(results) if results else "没有待确认的异步领取")
    return 0


# ------------------------------------------------------------------ 多账号管理
def cmd_accounts(cfg: dict, args) -> int:
    """管理某平台的批量账号：列出 / 抓取当前凭证 / 删除。"""
    platform = (args.platform or "").strip()
    if platform not in platforms.keys():
        print(f"未知平台：{platform}（可选 {'/'.join(platforms.keys())}）")
        return 2
    spec = platforms.get(platform)
    path = cfg.get("_path") or os.path.join(str(ROOT), config.CONFIG_NAME)
    action = getattr(args, "account_action", "") or "list"

    if action == "list":
        items = settings_mod.platform_accounts(cfg, platform)
        if not items:
            print(f"{spec.label} 还没有添加账号。用 `accounts --platform {platform} --add` 抓取当前登录凭证。")
            return 0
        print(f"{spec.label} 的账号（{len(items)} 个）：")
        print("-" * 60)
        for item in items:
            mark = "✔" if item.get("enabled", True) else "✘"
            label = item.get("label") or item.get("id", "")
            saved = item.get("fetched_at") or "—"
            has = "已存" if account_store.load_credential(platform, item.get("id", "")) else "无快照"
            print(f"  {mark} {pad(str(label), 20)} {pad(has, 8)} 抓取于 {saved}")
            print(f"      id={item.get('id')}")
        return 0

    if action == "add":
        if not callable(spec.capture_credential):
            print(f"{spec.label} 暂不支持快照多账号（只能用单账号或手动配置）。")
            return 2
        state = spec.capture_credential()
        if not isinstance(state, LoginState) or not state.ok or not state.data:
            msg = state.message if isinstance(state, LoginState) else "抓取失败"
            print(f"抓取凭证失败：{msg}")
            print("请先在对应客户端登录一个账号，再执行本命令。")
            return 1
        cred = dict(state.data)
        sub = str(cred.get("account_id") or cred.get("uid") or "")
        aid = account_store.new_id(platform, seed=sub or str(cred.get("token") or ""))
        label_fn = getattr(spec, "account_label", None)
        label = label_fn(cred) if callable(label_fn) else (state.account or aid)
        account_store.save_credential(platform, aid, cred)
        items = settings_mod.platform_accounts(cfg, platform)
        if not any(it.get("id") == aid for it in items):
            items.append(account_store.to_config(
                account_store.AccountRef(id=aid, label=label, source="client",
                                         fetched_at=time.strftime("%Y-%m-%d %H:%M:%S"))))
        settings_mod.save_config(path, settings_mod.set_platform_accounts(cfg, platform, items))
        print(f"已添加账号「{label}」(id={aid}) 到 {spec.label}，可继续登录下一个账号再抓取。")
        print("注意：请先抓取并验证当前账号，再切换/退出登录，避免凭证被吊销。")
        return 0

    if action == "remove":
        aid = (getattr(args, "account_id", "") or "").strip()
        if not aid:
            print("要用 --account-id 指定要删除的账号 id（见 accounts --platform X 列表）。")
            return 2
        items = [it for it in settings_mod.platform_accounts(cfg, platform)
                 if str(it.get("id")) != aid]
        account_store.delete_credential(platform, aid)
        settings_mod.save_config(path, settings_mod.set_platform_accounts(cfg, platform, items))
        print(f"已从 {spec.label} 移除账号 {aid}（数据目录/文件未动）。")
        return 0

    print(f"未知操作：{action}")
    return 2


# ------------------------------------------------------------------ 校准点击坐标
def cmd_teach(cfg: dict, args) -> int:
    from . import gui

    path = cfg.get("_path") or os.path.join(str(ROOT), config.CONFIG_NAME)
    try:
        point = gui.record_point(args.platform)
    except gui.GuiUnavailable as e:
        print(f"无法校准：{e}")
        return 2

    data = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
    data.setdefault(args.platform, {})["gui_click"] = point
    data[args.platform].setdefault("gui_fallback", True)
    data[args.platform].setdefault("enabled", True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"已写入 {path}：{args.platform}.gui_click = {point}")
    return 0


# ------------------------------------------------------------------ 定时任务
def _task_script() -> Path:
    return ROOT / "scripts" / "install_task.ps1"


TASK_NAME = settings_mod.TASK_NAME


def _missing_script(cmd: list[str]) -> str:
    """命令里引用的 ps1 脚本不存在时返回路径（打包态没有 scripts 目录，返回空串）。"""
    if cmd[0] != "powershell.exe" or "-File" not in cmd:
        return ""
    path = cmd[cmd.index("-File") + 1]
    return "" if Path(path).exists() else path


def cmd_install_task(args) -> int:
    # 打包成 exe 时没有 scripts 目录：settings.task_command 会改用 schtasks 直接登记 exe
    platform = (args.platform or "").strip()
    if not platform:
        print("要用 --platform 指定平台，例如：run.py install-task --platform qoder --time 10:10")
        return 2
    if platform not in platforms.keys():
        print(f"未知平台：{platform}（可选 {'/'.join(platforms.keys())}）")
        return 2
    cmd = settings_mod.task_command(str(ROOT), args.time, platform)
    missing = _missing_script(cmd)
    if missing:
        print(f"缺少脚本：{missing}")
        return 2
    if args.dry_run:
        print("将执行：", subprocess.list2cmdline(cmd))
        return 0
    print(f"注册定时任务：{settings_mod.task_name(platform)} 每天 {args.time} 只跑 {LABELS.get(platform, platform)}")
    return subprocess.call(cmd)


def cmd_uninstall_task(args) -> int:
    platform = (args.platform or "").strip()
    if not platform:
        print("要用 --platform 指定平台，例如：run.py uninstall-task --platform qoder")
        return 2
    cmd = settings_mod.remove_task_command(str(ROOT), platform)
    missing = _missing_script(cmd)
    if missing:
        print(f"缺少脚本：{missing}")
        return 2
    if args.dry_run:
        print("将执行：", subprocess.list2cmdline(cmd))
        return 0
    return subprocess.call(cmd)


# ------------------------------------------------------------------ 其它
def repair_stale_tasks(cfg: dict, quiet: bool = False) -> list[str]:
    """把「动作指向的程序已不存在」的定时任务按原时间原地重建。

    项目文件夹被移动/改名后，计划任务仍指向旧路径，每天触发都会 0x80070002 失败；
    这里用当前程序路径重建，时间优先沿用任务里已登记的时刻。
    """
    fixed: list[str] = []
    for spec in platforms.all_specs():
        try:
            info = settings_mod.task_info(spec.key)
        except Exception:
            continue
        if not info.registered or not info.stale:
            continue
        when = info.time_text or settings_mod.schedule_of(cfg, spec.key).get("time") or config.DEFAULT_TIME
        cmd = _rebuild_command(spec.key, info, when)
        if not cmd or _missing_script(cmd):
            continue
        try:
            rc = subprocess.call(cmd)
        except OSError:
            rc = -1
        if rc == 0:
            fixed.append(spec.key)
            if not quiet:
                print(f"已重建定时任务：{settings_mod.task_name(spec.key)} 每天 {when}")
    return fixed


def _rebuild_command(platform: str, info, when: str) -> list[str]:
    """按原任务的运行方式重建命令：原来直接跑 exe 的仍跑 exe，原来走脚本的仍走脚本。"""
    program = settings_mod.action_program(info.action)
    if program.lower().endswith(".exe"):
        # 项目搬家时 exe 也跟着搬：按相对位置找现在的 exe
        candidate = ROOT / "dist" / Path(program).name
        frozen = settings_mod._frozen_exe()
        if not candidate.exists() and frozen:
            candidate = Path(frozen)
        if candidate.exists():
            action = f'"{candidate}" run --only {platform} --no-notify --source scheduled'
            return ["schtasks", "/Create", "/SC", "DAILY", "/ST", when,
                    "/TN", settings_mod.task_name(platform), "/TR", action, "/F"]
    return settings_mod.task_command(str(ROOT), when, platform)


def cmd_repair_tasks(cfg: dict, args) -> int:
    fixed = repair_stale_tasks(cfg, quiet=bool(getattr(args, "dry_run", False)))
    if not fixed:
        print("没有发现路径失效的定时任务，无需修复")
        return 0
    if getattr(args, "dry_run", False):
        print("需要重建：" + "、".join(LABELS.get(k, k) for k in fixed))
        return 0
    print("已修复 " + "、".join(LABELS.get(k, k) for k in fixed))
    return 0


def cmd_ui(cfg: dict | None = None) -> int:
    from .ui import app as ui_app
    if cfg:
        # 打开界面时顺手把搬家后失效的定时任务接回新路径，用户不用手动重设
        try:
            repair_stale_tasks(cfg, quiet=True)
        except Exception:
            pass
    return ui_app.main([])


def cmd_platforms() -> int:
    print(f"{pad('键', 12)}{pad('名称', 12)}说明")
    print("-" * 60)
    for spec in platforms.all_specs():
        print(f"{pad(spec.key, 12)}{pad(spec.label, 12)}{spec.summary}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="run.py", description="每日自动签到：WorkBuddy / Qoder / Trae CN / 豆包")
    parser.add_argument("--version", action="version", version=f"sign_in {VERSION}")
    parser.add_argument("--config", default=None, help="配置文件路径（默认 ./config.json）")
    sub = parser.add_subparsers(dest="cmd")

    p_run = sub.add_parser("run", help="执行签到")
    p_run.add_argument("--only", default="", help="只跑指定平台，如 trae,qoder")
    p_run.add_argument("--dry-run", action="store_true", help="只打印将要发出的请求")
    p_run.add_argument("--no-notify", action="store_true", help="跳过推送")
    p_run.add_argument("--source", choices=("manual", "scheduled"), default="manual",
                       help="记录来源：manual=手动，scheduled=定时任务（默认 manual）")

    sub.add_parser("check", help="配置体检（不发请求）")
    sub.add_parser("doctor", help="环境 + 配置全面体检")
    sub.add_parser("platforms", help="列出已注册的平台")
    sub.add_parser("ui", help="打开图形界面")
    p_quota = sub.add_parser("quota", help="查看每个平台的额度与用量")
    p_quota.add_argument("--only", default="", help="只看指定平台，如 trae,qoder")
    p_quota.add_argument("--details", action="store_true", help="同时打印额度构成/记录明细")
    p_recheck = sub.add_parser("recheck", help="复查异步受理的签到是否到账")
    p_recheck.add_argument("--only", default="", help="只复查指定平台，如 doubao")
    p_accounts = sub.add_parser("accounts", help="管理某平台的批量账号")
    p_accounts.add_argument("--platform", default="", help="平台 key，如 trae（必填）")
    p_accounts.add_argument("--add", dest="account_action", action="store_const",
                            const="add", help="抓取当前登录凭证，添加一个账号")
    p_accounts.add_argument("--remove", dest="account_action", action="store_const",
                            const="remove", help="删除账号（配合 --account-id）")
    p_accounts.add_argument("--account-id", default="", help="要删除的账号 id")

    p_teach = sub.add_parser("teach", help="校准客户端签到按钮坐标")
    p_teach.add_argument("platform", choices=list(platforms.keys()))

    p_task = sub.add_parser("install-task", help="给单个平台注册定时任务")
    p_task.add_argument("--platform", default="", help="平台 key，如 qoder（必填）")
    p_task.add_argument("--time", default="10:10", help="每日执行时间 HH:MM")
    p_task.add_argument("--dry-run", action="store_true")
    p_uninstall = sub.add_parser("uninstall-task", help="删除某个平台的定时任务")
    p_uninstall.add_argument("--platform", default="", help="平台 key，如 qoder（必填）")
    p_uninstall.add_argument("--dry-run", action="store_true")
    p_repair = sub.add_parser("repair-tasks", help="重建指向已失效路径的定时任务")
    p_repair.add_argument("--dry-run", action="store_true", help="只列出需要重建的任务")

    args = parser.parse_args(argv)
    cmd = args.cmd or "run"
    if cmd == "run" and not hasattr(args, "only"):
        args.only, args.dry_run, args.no_notify = "", False, False

    if cmd == "platforms":
        return cmd_platforms()
    if cmd == "ui":
        return cmd_ui(config.load(args.config))

    cfg = config.load(args.config)

    if cmd == "quota":
        return cmd_quota(cfg, args)

    if cmd == "recheck":
        return cmd_recheck(cfg, args)
    if cmd == "accounts":
        return cmd_accounts(cfg, args)

    if cmd == "check":
        path = cfg.get("_path") or ""
        if path and not os.path.exists(path):
            created = config.ensure_config(os.path.dirname(os.path.abspath(path)))
            print(f"已生成默认配置：{created}（填好凭证后把 enabled 改成 true）")
            cfg = config.load(args.config)
        return cmd_check(cfg)
    if cmd == "doctor":
        print(f"sign_in {VERSION}")
        return cmd_check(cfg, verbose=True)
    if cmd == "run":
        return cmd_run(cfg, args)
    if cmd == "teach":
        return cmd_teach(cfg, args)
    if cmd == "install-task":
        return cmd_install_task(args)
    if cmd == "uninstall-task":
        return cmd_uninstall_task(args)
    if cmd == "repair-tasks":
        return cmd_repair_tasks(cfg, args)
    parser.print_help()
    return 2
