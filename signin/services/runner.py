"""业务编排：按注册表逐个执行平台，汇总结果与退出码。

这里没有 if/elif：加平台后自动被调度。
"""
from .. import platforms
from ..core import accounts as account_store
from ..core import http
from ..core.models import CheckinResult, LoginState, Status, pad


def build_client(cfg: dict) -> http.Client:
    rt = cfg.get("runtime") or {}
    return http.Client(
        timeout=rt.get("timeout", 20),
        retries=rt.get("retries", 3),
        backoff=rt.get("backoff", 1.0),
    )


def _enabled_accounts(spec, section: dict) -> list[tuple[object, dict | None]]:
    """返回该平台参与签到的 [(AccountRef, 快照凭证|None)]。

    - 未配置 accounts：返回 [(None, None)]，走原来的单账号路径。
    - 配置了 accounts：逐项取快照；快照缺失时尝试用 capture_credential() 现抓一次，
      这样"添加账号后没手动抓取"也能工作，且与"快照优先、回退实时"的业界做法一致。
    """
    items = (section or {}).get("accounts") or []
    if not items:
        return [(None, None)]
    out = []
    for item in items:
        ref = account_store.account_from_config(spec.key, item)
        if ref is None or not ref.enabled:
            continue
        cred = account_store.load_credential(spec.key, ref.id)
        if cred is None and callable(getattr(spec, "capture_credential", None)):
            try:
                state = spec.capture_credential()
                if isinstance(state, LoginState) and state.ok and state.data:
                    cred = dict(state.data)
                    account_store.save_credential(spec.key, ref.id, cred)
            except Exception:
                cred = None
        out.append((ref, cred))
    return out or [(None, None)]


def _run_platform(spec, client, section: dict, dry_run: bool) -> CheckinResult | list[CheckinResult]:
    """返回单条结果（single/native）或多条结果（runner 批量）。"""
    # native（豆包）自己内部批量：原样单次调用，绝不按账号展开（防 M×N）
    if spec.batch_mode != "runner":
        return spec.run(client, section, dry_run=dry_run)

    pairs = _enabled_accounts(spec, section)
    # 没配账号（单账号兼容路径）：仍走 spec.run 原逻辑
    if len(pairs) == 1 and pairs[0][0] is None:
        return spec.run(client, section, dry_run=dry_run)

    results: list[CheckinResult] = []
    for ref, cred in pairs:
        acct_section = account_store.merge_section(section, cred or {})
        try:
            r = spec.run(client, acct_section, dry_run=dry_run)
        except Exception as e:
            r = CheckinResult(spec.key, Status.FAILED, f"未预期异常：{type(e).__name__}: {e}")
        r.account = ref.id
        r.account_label = ref.label or ref.short_id
        # 日志/历史里带账号名，便于区分（native 结果自带账号名，不走这里）
        r.message = f"[{r.account_label}] {r.message}".strip()
        results.append(r)
    return results


def run_all(cfg: dict, client=None, only=None, dry_run: bool = False, log=None, on_result=None) -> list[CheckinResult]:
    """按启用状态逐个执行，单个平台/账号抛异常不影响其它平台/账号。"""
    client = client or build_client(cfg)
    results: list[CheckinResult] = []

    for spec in platforms.all_specs():
        if only and spec.key not in only:
            continue
        section = cfg.get(spec.key) or {}
        if not section.get("enabled"):
            continue
        try:
            produced = _run_platform(spec, client, section, dry_run)
        except Exception as e:
            produced = CheckinResult(spec.key, Status.FAILED, f"未预期异常：{type(e).__name__}: {e}")
        batch = produced if isinstance(produced, list) else [produced]
        for result in batch:
            results.append(result)
            if log:
                log.info(result.line())
            if on_result:
                on_result(result)
    return results


def summary(results: list[CheckinResult]) -> str:
    if not results:
        return "没有启用的平台（先编辑 config.json，或在界面里勾选）"
    lines = [pad("平台", 12) + pad("结果", 6) + pad("积分", 8) + "说明"]
    lines.append("-" * 60)
    for r in results:
        lines.append(r.line())
    ok = sum(1 for r in results if r.is_ok)
    need = sum(1 for r in results if r.status == Status.NEED_SETUP)
    badge = sum(1 for r in results if r.status == Status.FAILED)
    lines.append("-" * 60)
    lines.append(f"合计 {len(results)} 个平台：成功/已签 {ok}，需配置 {need}，失败 {badge}")
    return "\n".join(lines)


def exit_code(results: list[CheckinResult]) -> int:
    return 1 if any(r.status == Status.FAILED for r in results) else 0
