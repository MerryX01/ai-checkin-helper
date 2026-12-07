"""多账号基础设施：凭证快照库 + 账号引用 + 汇总。

设计要点（来自 v3 方案 docs/BATCH_ACCOUNTS_DESIGN.md）：
- 一个账号 = vault 里一份加密凭证快照；config 只存账号元数据，不存凭证。
- 凭证用 Windows DPAPI（secrets.protect）加密落盘，跨机器/换用户解不开是正常的。
- 快照优先、无快照时回退平台的 login_state()，这一点与 dsh-checkin-all 一致。
- 全部纯标准库，不新增第三方依赖。
"""
from __future__ import annotations

import base64
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from ..core import config, secrets
from .models import STATUS_CN, CheckinResult, QuotaSnapshot, Status

VAULT_DIR = "accounts"
VAULT_NAME = "vault.json"


@dataclass
class AccountRef:
    """一个参与批量签到的账号（不含凭证，凭证单独存 vault）。"""

    id: str
    label: str = ""
    source: str = "client"       # client（客户端抓取）| manual（手动粘贴）
    enabled: bool = True
    fetched_at: str = ""
    note: str = ""

    @property
    def short_id(self) -> str:
        return self.id.split(":", 1)[-1][:8]


def vault_path(path: str | Path | None = None) -> Path:
    return Path(path) if path else config.ROOT / VAULT_DIR / VAULT_NAME


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, json.JSONDecodeError):
        return {}


def _write(data: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # 0600：只让当前用户读写（Windows 上 chmod 意义有限，主要靠 DPAPI 保护内容）
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)


def save_credential(platform: str, account_id: str, cred: dict,
                    path: str | Path | None = None) -> None:
    """加密保存一个账号的凭证快照。cred 里的明文绝不落盘。"""
    if not platform or not account_id:
        raise ValueError("platform / account_id 不能为空")
    target = vault_path(path)
    data = _read(target)
    blob = secrets.protect(json.dumps(cred, ensure_ascii=False).encode("utf-8"))
    data.setdefault(platform, {})[str(account_id)] = {
        "blob": base64.b64encode(blob).decode("ascii"),
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    _write(data, target)


def load_credential(platform: str, account_id: str,
                    path: str | Path | None = None) -> dict | None:
    """读取并解密一个账号的凭证快照；不存在/损坏都返回 None。"""
    entry = (_read(vault_path(path)).get(platform) or {}).get(str(account_id))
    if not isinstance(entry, dict) or not entry.get("blob"):
        return None
    try:
        raw = base64.b64decode(entry["blob"])
        plain = secrets._unprotect(raw)
        doc = json.loads(plain.decode("utf-8"))
        return doc if isinstance(doc, dict) else None
    except (ValueError, RuntimeError, UnicodeError, json.JSONDecodeError):
        return None


def delete_credential(platform: str, account_id: str,
                      path: str | Path | None = None) -> None:
    target = vault_path(path)
    data = _read(target)
    section = data.get(platform)
    if isinstance(section, dict):
        section.pop(str(account_id), None)
        if not section:
            data.pop(platform, None)
    _write(data, target)


def stored_ids(platform: str, path: str | Path | None = None) -> list[str]:
    section = _read(vault_path(path)).get(platform) or {}
    return [str(k) for k in section if isinstance(section.get(k), dict) and section[k].get("blob")]


def new_id(platform: str, label: str = "", seed: str = "") -> str:
    """生成稳定账号 id：优先用账号标识 seed 派生，否则用 uuid。"""
    import hashlib
    if seed:
        digest = hashlib.sha1(f"{platform}\0{seed}".encode("utf-8")).hexdigest()[:10]
        return f"client:{platform}:{digest}"
    return f"manual:{platform}:{uuid.uuid4().hex[:10]}"


def account_from_config(platform: str, item: dict) -> AccountRef | None:
    """把 config 里的账号元数据项转成 AccountRef。"""
    if not isinstance(item, dict):
        return None
    aid = str(item.get("id") or "").strip()
    if not aid:
        return None
    return AccountRef(
        id=aid,
        label=str(item.get("label") or "").strip(),
        source=str(item.get("source") or "client"),
        enabled=bool(item.get("enabled", True)),
        fetched_at=str(item.get("fetched_at") or ""),
        note=str(item.get("note") or ""),
    )


def to_config(ref: AccountRef) -> dict:
    return {
        "id": ref.id,
        "label": ref.label,
        "source": ref.source,
        "enabled": bool(ref.enabled),
        "fetched_at": ref.fetched_at,
        "note": ref.note,
    }


def merge_section(section: dict, cred: dict) -> dict:
    """公共参数 + 快照凭证合成一个可传给 spec.run 的 section。

    快照里的 token/cookie/device_id 等键名与各平台 run() 读的字段一致，
    因此直接覆盖即可，不需要改任何平台的签到协议。
    """
    merged = dict(section or {})
    for key, value in (cred or {}).items():
        if key.startswith("_") or key == "enabled":
            continue
        merged[key] = value
    return merged


def aggregate(results: list[tuple[str, CheckinResult]], platform: str) -> CheckinResult:
    """多账号汇总：任一成功即成功，积分累加，失败点名、不影响其他。

    与豆包 _aggregate 和 dsh-checkin-all 的汇总规则一致。
    """
    pairs = [(label, r) for label, r in results if isinstance(r, CheckinResult)]
    if not pairs:
        return CheckinResult(platform, Status.SKIPPED, "没有启用的账号")
    statuses = [r.status for _, r in pairs]
    if Status.FAILED in statuses:
        status = Status.FAILED
    elif Status.OK in statuses:
        status = Status.OK
    elif Status.ALREADY in statuses:
        status = Status.ALREADY
    elif Status.NEED_SETUP in statuses:
        status = Status.NEED_SETUP
    else:
        status = Status.SKIPPED
    lines = [f"{label}：{STATUS_CN.get(r.status.value, r.status.value)} {r.message}".strip()
             for label, r in pairs]
    credits = sum(r.credits for _, r in pairs if isinstance(r.credits, (int, float))) or None
    detail = {
        "batch": True,
        "accounts": {
            label: {"status": r.status.value, "message": r.message, "detail": r.detail}
            for label, r in pairs
        },
    }
    return CheckinResult(platform, status, " ｜ ".join(lines), credits, detail)


def merge_snapshots(snaps: list[tuple[str, QuotaSnapshot]], platform: str) -> QuotaSnapshot:
    """多账号额度快照合并（对齐豆包 quota 的合并规则）。"""
    pairs = [(label, s) for label, s in snaps if isinstance(s, QuotaSnapshot)]
    if not pairs:
        return QuotaSnapshot(platform, Status.SKIPPED, "没有启用的账号")
    statuses = [s.status for _, s in pairs]
    if Status.FAILED in statuses:
        status = Status.FAILED
    elif Status.NEED_SETUP in statuses and Status.OK not in statuses:
        status = Status.NEED_SETUP
    else:
        status = Status.OK
    totals = [s.total for _, s in pairs if s.total is not None]
    used = [s.used for _, s in pairs if s.used is not None]
    balances = [s.balance for _, s in pairs if s.balance is not None]
    earned = [s.today_earned for _, s in pairs if s.today_earned is not None]
    details = [item for _, s in pairs for item in s.details]
    return QuotaSnapshot(
        platform, status, " ｜ ".join(s.message for _, s in pairs),
        sum(balances) if len(balances) == len(pairs) else None,
        sum(totals) if totals else None,
        sum(used) if used else None,
        next((s.unit for _, s in pairs if s.unit), "credits"),
        today_earned=sum(earned) if earned else None,
        details=details,
        source="批量读取：每个账号的额度快照",
        raw={"accounts": {label: s.raw for label, s in pairs}},
    )
