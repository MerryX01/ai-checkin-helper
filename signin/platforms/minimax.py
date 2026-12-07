"""MiniMax Code：从本机客户端登录态读 accessToken → 查签到面板 → 领取当天积分。

协议来自 MiniMax Code 桌面端自己调用的接口，凭据只读、不落盘、不做 refresh
（refresh token 是一次性的，刷新会写坏 App 自己的凭据，所以这里过期就提示重新登录）：
  GET  <origin>/minimax-cloud/api/v1/signin/status?timezone_id=<IANA>
  POST <origin>/minimax-cloud/api/v1/signin/claim?timezone_id=<IANA>
  GET  <origin>/minimax-cloud/api/v1/credit/details

凭据在 `~/.minimax/auth/<buildEnv>/<region>/mcode-public/auth.json`：
  records 的 key 是 `com.minimax.mcode.oauth.<env>.<region>\\0<account>`，
  account = base64url(sha256("<authHome>\\0mcode-public"))；记录里 accessToken 就是令牌。
网关按 region 分：cn → agent.minimax.cn，en → agent.minimax.io。

签到面板 days[7]：day_no / points / bonus_points / status / is_today；
  status 1 未到、2 可领、3 已领、4 不可用；claim_result 1 领取成功、2 今天已领。
「今天」按 timezone_id 算，缺失会报 invalid timezone_id，本项目统一用北京时间。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
import urllib.parse
from pathlib import Path

from ..core.models import (CheckinResult, LoginState, QuotaSnapshot, Status, fmt_epoch,
                           fmt_number)
from .base import FieldSpec, PlatformSpec
from .registry import register

CLIENT_ID = "mcode-public"
DEFAULT_TIMEZONE = "Asia/Shanghai"          # 本项目统一按北京时间算「今天」
DATA_DIR_NAMES = (".minimax", ".mavis")     # 老版本 .mavis 是同一处的软链
SERVICE_PREFIX = "com.minimax.mcode.oauth."

# region -> {buildEnv: 网关}；与 MiniMax Code 客户端一致，prod 是常规环境
MATRIX_ORIGINS = {
    "cn": {"prod": "https://agent.minimax.cn",
           "staging": "https://matrix-pre.xaminim.com",
           "test": "https://matrix-test.xaminim.com"},
    "en": {"prod": "https://agent.minimax.io",
           "staging": "https://matrix-overseas-pre.xaminim.com",
           "test": "https://matrix-overseas-test.xaminim.com"},
}
DEFAULT_ORIGIN = "https://agent.minimax.cn"

# 面板 / 领取状态码（见模块头注释）
DAY_UPCOMING, DAY_CLAIMABLE, DAY_CLAIMED, DAY_DISABLED = 1, 2, 3, 4
CLAIM_OK, CLAIM_ALREADY = 1, 2

HEADERS = {
    "accept": "application/json",
    "user-agent": "MiniMaxCode",
    "x-mavis-desktop-channel": "desktop",
}


def _result(status: Status, message: str = "",
            credits: int | None = None, detail: dict | None = None) -> CheckinResult:
    return CheckinResult("minimax", status, message, credits, detail or {})


# ---------------------------------------------------------------- 凭据读取

def _data_dir() -> Path:
    """MiniMax Code 数据目录：环境变量优先，然后 ~/.minimax，老版本 ~/.mavis。"""
    override = (os.environ.get("MINIMAX_DATA_DIR") or "").strip()
    if override:
        return Path(override)
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    for name in DATA_DIR_NAMES:
        candidate = home / name
        if candidate.is_dir():
            return candidate
    return home / DATA_DIR_NAMES[0]


def _auth_home(data_dir: Path | None = None) -> Path:
    return (data_dir or _data_dir()) / "auth"


def _credential_account(auth_home: Path) -> str:
    """records key 里的 account 段：sha256 前 32 字节的 base64url（无 padding）。"""
    seed = f"{auth_home}\0{CLIENT_ID}"
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _pick_record(records: dict, build_env: str, region: str, auth_home: Path) -> dict | None:
    """先按精确 key 取；跨机器拷来的凭据路径不同，再按 service 前缀兜底取最新代次。"""
    if not isinstance(records, dict):
        return None
    service = f"{SERVICE_PREFIX}{build_env}.{region}"
    exact = f"{service}\0{_credential_account(auth_home)}"
    if isinstance(records.get(exact), dict):
        return records[exact]
    candidates = [
        (key, value) for key, value in records.items()
        if str(key).startswith(service + "\0") and isinstance(value, dict)
        and isinstance(value.get("accessToken"), str) and value["accessToken"]
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda kv: int(kv[1].get("generation") or 0), reverse=True)
    return candidates[0][1]


def _namespaces(data_dir: Path) -> list[tuple[str, str, Path]]:
    """列出装了凭据的 (buildEnv, region, auth.json)，按最近改动排序。"""
    auth = _auth_home(data_dir)
    out = []
    try:
        envs = list(auth.iterdir())
    except OSError:
        return out
    for env_dir in envs:
        if not env_dir.is_dir() or not re.fullmatch(r"[a-z]+", env_dir.name, re.I):
            continue
        try:
            regions = list(env_dir.iterdir())
        except OSError:
            continue
        for region_dir in regions:
            if not region_dir.is_dir() or region_dir.name not in ("cn", "en"):
                continue
            cred = region_dir / CLIENT_ID / "auth.json"
            if cred.is_file():
                out.append((env_dir.name, region_dir.name, cred))
    out.sort(key=lambda ns: ns[2].stat().st_mtime if ns[2].exists() else 0, reverse=True)
    return out


def login_state() -> LoginState:
    """从 MiniMax Code 客户端的 auth.json 里读 accessToken（只读，不刷令牌）。"""
    data_dir = _data_dir()
    auth = _auth_home(data_dir)
    namespaces = _namespaces(data_dir)
    if not namespaces:
        return LoginState(False, message=(
            "没找到 MiniMax Code 登录记录：先安装并登录一次 MiniMax Code 客户端"
            f"（查找位置 {auth}）"))
    for build_env, region, cred_path in namespaces:
        try:
            doc = json.loads(cred_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        record = _pick_record(doc.get("records") if isinstance(doc, dict) else None,
                              build_env, region, auth)
        if not record:
            continue
        token = str(record.get("accessToken") or "").strip()
        if not token:
            continue
        expires = int(record.get("expiresAtMs") or 0)
        if expires and expires / 1000 <= time.time():
            return LoginState(False, message=(
                "MiniMax Code 登录态已过期（本机凭据只读，不会自动刷新）："
                "打开客户端重新登录一次"))
        return LoginState(True, account=f"{region} · {build_env}", data={
            "token": token,
            "build_env": build_env,
            "region": region,
            "expires_at_ms": expires,
            "generation": int(record.get("generation") or 0),
            "origin": matrix_origin(build_env, region),
        })
    return LoginState(False, message="MiniMax Code 的 auth.json 里没有可用的 accessToken：在客户端重新登录一次")


def matrix_origin(build_env: str, region: str) -> str:
    """签到网关：按 region/buildEnv 选，未知值退回 cn prod。"""
    return (MATRIX_ORIGINS.get(region) or MATRIX_ORIGINS["cn"]).get(build_env) or DEFAULT_ORIGIN


# ---------------------------------------------------------------- 协议

def _origin_url(section: dict, state: LoginState | None = None) -> tuple[str, str, str]:
    """返回 (网关, buildEnv, region)；显式 base_url 优先，否则按登录态推，再退默认 cn prod。"""
    explicit = (section.get("base_url") or "").strip().rstrip("/")
    state = state if (state is not None and state.ok) else None
    build_env = str(state.data.get("build_env") or "prod") if state else "prod"
    region = str(state.data.get("region") or "cn") if state else "cn"
    origin = explicit or (str(state.data.get("origin") or "") if state else "") or matrix_origin(build_env, region)
    return origin, build_env, region


def _tz(section: dict) -> str:
    return (section.get("timezone") or "").strip() or DEFAULT_TIMEZONE


def _headers(token: str, with_json: bool = False) -> dict:
    headers = dict(HEADERS)
    headers["Authorization"] = f"Bearer {token}"
    if with_json:
        headers["Content-Type"] = "application/json"
    return headers


def _tz_path(section: dict) -> str:
    return "?timezone_id=" + urllib.parse.quote(_tz(section), safe="")


def _status_path(section: dict) -> str:
    return "/minimax-cloud/api/v1/signin/status" + _tz_path(section)


def _claim_path(section: dict) -> str:
    return "/minimax-cloud/api/v1/signin/claim" + _tz_path(section)


def _data_of(resp) -> dict | None:
    """MiniMax 的响应包在 {base_resp:{status_code}, data:{...}} 里；非 0 业务码视为不可用。"""
    body = resp.json
    if not isinstance(body, dict):
        return None
    base = body.get("base_resp") if isinstance(body.get("base_resp"), dict) else {}
    code = base.get("status_code")
    if code is not None and code != 0:
        return {"__error__": str(base.get("status_msg") or f"业务码 {code}")}
    data = body.get("data")
    return data if isinstance(data, dict) else None


def _int(value) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _panel_days(data: dict) -> list[dict]:
    days = data.get("days") if isinstance(data, dict) else None
    return [d for d in days if isinstance(d, dict)] if isinstance(days, list) else []


def _today(data: dict) -> dict | None:
    return next((d for d in _panel_days(data) if d.get("is_today")), None)


def _points(day: dict | None) -> int:
    if not day:
        return 0
    return (_int(day.get("points")) or 0) + (_int(day.get("bonus_points")) or 0)


# ---------------------------------------------------------------- 签到

def run(client, section: dict, dry_run: bool = False) -> CheckinResult:
    token = (section.get("token") or "").strip()
    state = None
    if not token:
        state = login_state()
        if state.ok:
            token = str(state.data.get("token") or "")
    if not token:
        return _result(Status.NEED_SETUP,
                       (state.message if state else "") or
                       "还没读到 MiniMax Code 登录态：在客户端登录一次，再点「刷新登录状态」")

    origin, _, _ = _origin_url(section, state)
    if dry_run:
        return _result(Status.SKIPPED,
                       f"dry-run：将 GET {origin}{_status_path(section)} → "
                       f"可领时 POST {origin}{_claim_path(section)}")

    status_resp = client.get(origin + _status_path(section), headers=_headers(token))
    if status_resp.status in (401, 403):
        return _result(Status.NEED_SETUP,
                       f"登录已失效（HTTP {status_resp.status}）：打开 MiniMax Code 客户端重新登录一次")
    if not status_resp.ok:
        return _result(Status.FAILED, f"签到状态接口失败：{status_resp.snippet()}")

    panel = _data_of(status_resp)
    if not panel:
        return _result(Status.FAILED, f"签到状态返回异常：{status_resp.snippet()}")
    if "__error__" in panel:
        return _result(Status.FAILED, f"查询签到状态被拒绝：{panel['__error__']}")

    today = _today(panel)
    if today is None:
        return _result(Status.SKIPPED,
                       "签到表里没有今天（可能活动还没开始或已结束），不重复请求领取",
                       None, {"panel": panel})
    day_status = _int(today.get("status")) or DAY_DISABLED
    points = _points(today)
    if day_status == DAY_CLAIMED:
        return _result(Status.ALREADY, f"今日已领 {points} 积分，跳过", points, {"panel": panel})
    if day_status != DAY_CLAIMABLE:
        label = {DAY_UPCOMING: "未到", DAY_DISABLED: "不可用"}.get(day_status, f"status={day_status}")
        return _result(Status.SKIPPED, f"今天（第 {_int(today.get('day_no')) or 0} 天）{label}，暂无积分可领",
                       None, {"panel": panel})

    claim_resp = client.post(origin + _claim_path(section), headers=_headers(token, with_json=True),
                             json_body={})
    if claim_resp.status in (401, 403):
        return _result(Status.NEED_SETUP,
                       f"领取时登录已失效（HTTP {claim_resp.status}）：重新登录客户端")
    claimed = _data_of(claim_resp)
    if not claimed:
        return _result(Status.FAILED, f"领取接口返回异常：{claim_resp.snippet()}")
    if "__error__" in claimed:
        return _result(Status.FAILED, f"领取被拒绝：{claimed['__error__']}")

    result = _int(claimed.get("claim_result")) or 0
    granted = _int(claimed.get("points")) or points
    detail = {"claim": claimed, "panel": panel}
    if result == CLAIM_ALREADY:
        return _result(Status.ALREADY, f"今日已领 {granted} 积分（重复请求，服务端判定已领）",
                       granted, detail)
    if result != CLAIM_OK:
        return _result(Status.FAILED, f"领取失败：claim_result={result} {claim_resp.snippet()}",
                       None, detail)
    return _result(Status.OK, f"已领取 {granted} 积分", granted, detail)


# ---------------------------------------------------------------- 额度

def quota(client, section: dict) -> QuotaSnapshot:
    """读取积分明细（只读）：发放 / 剩余 / 已用，逐笔列出到期时间。"""
    token = (section.get("token") or "").strip()
    state = None
    if not token:
        state = login_state()
        if state.ok:
            token = str(state.data.get("token") or "")
    if not token:
        return QuotaSnapshot("minimax", Status.NEED_SETUP,
                             (state.message if state else "") or
                             "还没读到 MiniMax Code 登录态：在客户端登录一次")

    origin, _, _ = _origin_url(section, state)
    resp = client.get(origin + "/minimax-cloud/api/v1/credit/details", headers=_headers(token))
    if resp.status in (401, 403):
        return QuotaSnapshot("minimax", Status.NEED_SETUP,
                             f"登录已失效（HTTP {resp.status}）：重新打开 MiniMax Code 客户端登录")
    if not resp.ok or not isinstance(resp.json, dict):
        return QuotaSnapshot("minimax", Status.FAILED, f"积分明细接口返回异常：{resp.snippet()}")

    body = resp.json
    base = body.get("base_resp") if isinstance(body.get("base_resp"), dict) else {}
    code = base.get("status_code")
    if code is not None and code != 0:
        return QuotaSnapshot("minimax", Status.FAILED,
                             f"积分明细业务失败（{base.get('status_msg') or code}）", raw=body)
    entries = body.get("details")
    if not isinstance(entries, list):
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        entries = data.get("details")
    rows = [e for e in (entries or []) if isinstance(e, dict)]

    remaining = sum((_num(e.get("remaining_amount")) or 0) for e in rows)
    granted = sum((_num(e.get("granted_amount")) or 0) for e in rows)
    used = sum((_num(e.get("consumed_amount")) or 0) for e in rows)
    details = []
    for entry in rows:
        line = (f"剩余 {fmt_number(_num(entry.get('remaining_amount')))} / "
                f"发放 {fmt_number(_num(entry.get('granted_amount')))}，"
                f"已用 {fmt_number(_num(entry.get('consumed_amount')))}")
        expire = fmt_epoch(entry.get("expire_at_ms"), millis=True)
        if expire:
            line += f"，到期 {expire}"
        details.append((f"积分 {entry.get('credit_type', '')}", line))
    message = f"积分余额 {fmt_number(remaining)} / 累计发放 {fmt_number(granted)} credits"
    return QuotaSnapshot("minimax", Status.OK, message, remaining, granted, used, "credits",
                         details=details, source="GET agent.minimax.cn /minimax-cloud/api/v1/credit/details",
                         raw=body)


def _num(value):
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def check(section: dict) -> list[str]:
    if (section.get("token") or "").strip():
        return []
    state = login_state()
    return [] if state.ok else [state.message or "先在 MiniMax Code 客户端登录一次"]


SPEC = register(PlatformSpec(
    key="minimax",
    label="MiniMax Code",
    summary="自动读客户端 accessToken → 签到面板 → 领取当天积分",
    description=("只要在 MiniMax Code 客户端登录过一次，脚本就能从本机 auth.json 里读出 accessToken，"
                 "查当周签到面板并领取当天积分，领取前先看 status 避免重复请求。"
                 "登录态过期时不会自动刷新令牌（会写坏 App 凭据），重新在客户端登录一次即可。"),
    enabled_default=False,
    login_state=login_state,
    login_hint="在 MiniMax Code 客户端里登录一次即可",
    fields=(
        FieldSpec("token", "令牌", "secret", env="CHECKIN_MINIMAX_TOKEN", credential=True, advanced=True,
                  hint="高级项：accessToken，留空就自动读客户端登录态"),
        FieldSpec("base_url", "接口地址", "text", env="CHECKIN_MINIMAX_BASE_URL", advanced=True,
                  hint="高级项：留空自动按登录区选（cn → agent.minimax.cn，en → agent.minimax.io）"),
        FieldSpec("timezone", "时区", "text", default=DEFAULT_TIMEZONE, env="CHECKIN_MINIMAX_TIMEZONE",
                  advanced=True, hint="按 IANA 时区算「今天」，默认 Asia/Shanghai（北京时间）"),
    ),
    check=check,
    run=run,
    quota=quota,
))
