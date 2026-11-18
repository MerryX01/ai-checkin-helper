"""签到历史落盘：只记结果摘要，不记令牌/Cookie。

看板用它补齐「今天已经签到多少」，避免关掉界面后今天的收益变成「—」。
"""
import json
from datetime import date, datetime, timedelta
from pathlib import Path

from ..core import config
from ..core.models import CheckinResult, Status

FILE_NAME = "checkin_history.jsonl"


def default_path() -> Path:
    return config.ROOT / "logs" / FILE_NAME


def append(results: list[CheckinResult], when: datetime | None = None,
           path: str | Path | None = None, source: str = "manual") -> Path:
    """把结果摘要追加到 jsonl；source 标记来源（manual / scheduled）。"""
    target = Path(path) if path else default_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    when = when or datetime.now()
    source = str(source or "manual").strip() or "manual"
    with open(target, "a", encoding="utf-8") as f:
        for result in results:
            record = {
                "at": when.strftime("%Y-%m-%d %H:%M:%S"),
                "date": when.strftime("%Y-%m-%d"),
                "platform": result.platform,
                "status": result.status.value,
                "credits": result.credits,
                "message": result.message,
                "source": source,
            }
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return target


def load_records(days: int | None = None, path: str | Path | None = None,
                 source: str | None = None) -> list[dict]:
    """读取签到历史，按时间倒序返回，供界面「执行记录」面板展示。

    - 只读，不写任何文件；坏行/坏 JSON 跳过，兼容人工编辑过的 jsonl。
    - 旧记录没有 source 字段时补 "legacy"，不丢历史。
    - days 为最近 N 个自然日（按本机日期），None 表示全部。
    - source 为 manual/scheduled/legacy 时只返回对应来源，None 表示全部。
    """
    target = Path(path) if path else default_path()
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return []

    min_date = ""
    if days is not None:
        min_date = (date.today() - timedelta(days=max(0, int(days) - 1))).strftime("%Y-%m-%d")
    source_filter = str(source or "").strip() or None

    out: list[dict] = []
    for line in lines:
        try:
            row = json.loads(line)
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(row, dict):
            continue
        day = str(row.get("date") or "")
        if min_date and day < min_date:
            continue
        source = str(row.get("source") or "").strip()
        if source not in ("manual", "scheduled"):
            source = "legacy"
        if source_filter and source != source_filter:
            continue
        credits = row.get("credits")
        try:
            credits = int(credits) if credits is not None else None
        except (TypeError, ValueError):
            credits = None
        out.append({
            "at": str(row.get("at") or ""),
            "date": day,
            "platform": str(row.get("platform") or ""),
            "status": str(row.get("status") or "skipped"),
            "credits": credits,
            "message": str(row.get("message") or ""),
            "source": source,
        })
    out.sort(key=lambda r: r["at"], reverse=True)
    return out


def today_results(path: str | Path | None = None, today: date | None = None) -> dict[str, CheckinResult]:
    target = Path(path) if path else default_path()
    wanted = (today or date.today()).strftime("%Y-%m-%d")
    out: dict[str, CheckinResult] = {}
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return out
    for line in lines:
        try:
            row = json.loads(line)
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(row, dict) or row.get("date") != wanted:
            continue
        platform = str(row.get("platform") or "").strip()
        if not platform:
            continue
        try:
            status = Status(str(row.get("status") or "skipped"))
        except ValueError:
            status = Status.SKIPPED
        credits = row.get("credits")
        try:
            credits = int(credits) if credits is not None else None
        except (TypeError, ValueError):
            credits = None
        out[platform] = CheckinResult(platform, status, str(row.get("message") or ""), credits)
    return out
