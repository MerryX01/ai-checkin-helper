"""简约牛皮纸主题：米棕 / 浅褐色板 + 颜色插值工具。

整体是一张浅色牛皮纸：暖米底、卡纸面板、浅褐细描边、纸张阴影，
主色只用一种牛皮棕。不做渐变 / 光晕 / 呼吸 / 扫光，纸纹也是静态的一层。
mix() 是唯一的插值入口，fx.py / 各窗口都从这里取色。
"""

# 简约牛皮纸：Tk 无 alpha，全部实色
COLORS = {
    "bg":         "#EADFCB",  # 窗纸底色
    "bg_soft":    "#E3D6BE",  # 次级底色（说明块 / 表头）
    "card":       "#F8F2E4",  # 卡纸 / 面板
    "card_hi":    "#F2EAD8",  # 卡纸悬停 / 次按钮按下
    "inset":      "#FCF8EF",  # 输入框 / 日志 / 明细
    "border":     "#CDBA9C",  # 常规描边
    "border_hi":  "#AE9370",  # 悬停描边
    "text":       "#3B3228",  # 主文本·深褐墨
    "muted":      "#7C6A53",  # 次文本
    "accent":     "#8A6A46",  # 主色·牛皮棕
    "accent_dim": "#BFA98A",  # 主色暗态（禁用 / 次级强调）
    "accent2":    "#6E5334",  # 主色悬停
    "ok":         "#4C7A54",
    "warn":       "#946A1E",
    "err":        "#9E4A3C",
    "selection":  "#E6D5B8",  # 列表选中底
    "shadow":     "#D3C0A2",  # 纸面投影
}


def _parse(color: str) -> tuple[int, int, int]:
    color = color.strip().lstrip("#")
    if len(color) != 6:
        raise ValueError(f"只支持 #RRGGBB，收到 {color!r}")
    return (int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16))


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#%02X%02X%02X" % tuple(max(0, min(255, v)) for v in rgb)


def mix(c1: str, c2: str, t: float) -> str:
    """在两个颜色之间线性插值：t=0 → c1，t=1 → c2，越界自动截断。"""
    a, b = _parse(c1), _parse(c2)
    t = 0.0 if t < 0 else (1.0 if t > 1 else t)
    return _hex(tuple(round(x + (y - x) * t) for x, y in zip(a, b)))


def shade(color: str, factor: float) -> str:
    """把颜色压向黑色（factor<1）或提亮（factor>1，最多溢出到白）。"""
    rgb = _parse(color)
    return _hex(tuple(round(v * factor) for v in rgb))


def wave(t: float, period: float, pause: float = 0.0) -> float:
    """0→1→0 的平滑往复：升/降各占一半，起点终点各停留 pause 秒。

    牛皮纸主题不用它做界面动效，仅保留给 fx 引擎与单测。
    """
    if period <= 0:
        return 0.0
    span = period - 2 * pause
    if span <= 0:
        return 0.0
    x = t % period
    if x < pause or x >= pause + span:
        return 0.0
    u = (x - pause) / span
    tri = 1 - abs(2 * u - 1)          # 0→1→0 三角
    return tri * tri * (3 - 2 * tri)  # smoothstep：两端速度为 0，不闪眼


def loop(t: float, period: float) -> float:
    """0→1 的循环波（保留给 fx 引擎与单测）。"""
    if period <= 0:
        return 0.0
    return (t % period) / period
