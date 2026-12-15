# backend/domain/catalog/difficulty.py — 难度档位（AR / 蓝思）唯一解析实现
"""AR 与蓝思的档位表、解析与校验（2026-12-04 客户新需求）。

口径（甲方 2026-12-04 裁决）：
- AR 是 **8 个离散档位、互不重叠**；蓝思是 **13 个档位、互相重叠**（筛选按“重叠”）。
- 导入只接受表内档位（填错整行报错并列出可选值）；后台单本录入允许自定义，
  无法解析的原文保留并以 `lexile_status=1` 标记（不阻断保存）。
- BR 前缀 = 低于 0L，必须记负值（`BR70L-10L` → -70 ~ 10）。

为什么单独成模块：解析规则要被导入、单本录入、筛选、借书软提示共用，
**同一口径只能有一份来源**（红线 51）。档位清单也只在这里写一遍，后续从后端下发。
"""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal

#: AR 8 档：(档位原文, 下界, 上界)。互不重叠，中间有空隙。
AR_BANDS: tuple[tuple[str, Decimal, Decimal], ...] = (
    ("0-0.9", Decimal("0.0"), Decimal("0.9")),
    ("1-2.4", Decimal("1.0"), Decimal("2.4")),
    ("2.5-3.5", Decimal("2.5"), Decimal("3.5")),
    ("3.6-4.2", Decimal("3.6"), Decimal("4.2")),
    ("4.3-4.9", Decimal("4.3"), Decimal("4.9")),
    ("5.0-5.5", Decimal("5.0"), Decimal("5.5")),
    ("5.6-6.3", Decimal("5.6"), Decimal("6.3")),
    ("6.4-6.9", Decimal("6.4"), Decimal("6.9")),
)

AR_BAND_LABELS: tuple[str, ...] = tuple(b[0] for b in AR_BANDS)

#: 蓝思 13 档：(档位原文, 下界, 上界)。互相重叠；BR 为负值。
LEXILE_BANDS: tuple[tuple[str, int, int], ...] = (
    ("BR70L-10L", -70, 10),
    ("BR40L-160L", -40, 160),
    ("160L-310L", 160, 310),
    ("300L-450L", 300, 450),
    ("430L-530L", 430, 530),
    ("510L-620L", 510, 620),
    ("530L-810L", 530, 810),
    ("600L-850L", 600, 850),
    ("660L-930L", 660, 930),
    ("790L-940L", 790, 940),
    ("820L-1030L", 820, 1030),
    ("890L-1080L", 890, 1080),
    ("920L-1120L", 920, 1120),
)

LEXILE_BAND_LABELS: tuple[str, ...] = tuple(b[0] for b in LEXILE_BANDS)

#: 蓝思档 → 自动带入的 AR 档（甲方 2026-12-07 口径：新建/编辑**只选蓝思**，AR 不再手选）。
#: 为什么是"多对一"：AR 8 档较粗、蓝思 13 档较细且互相重叠，一一对应在数学上不成立；
#: 这里按甲方给的对照表归一（原始表里的 `500L-850L` 不在 13 档内，按笔误忽略）。
LEXILE_TO_AR: dict[str, str] = {
    "BR70L-10L": "0-0.9",
    "BR40L-160L": "0-0.9",
    "160L-310L": "1-2.4",
    "300L-450L": "1-2.4",
    "430L-530L": "1-2.4",
    "510L-620L": "2.5-3.5",
    "530L-810L": "2.5-3.5",
    "600L-850L": "2.5-3.5",
    "660L-930L": "3.6-4.2",
    "790L-940L": "3.6-4.2",
    "820L-1030L": "4.3-4.9",
    "890L-1080L": "5.0-5.5",
    "920L-1120L": "6.4-6.9",
}

#: 仅 `920L-1120L` 一档跨两个 AR（甲方原表同时写了 5.6-6.3 与 6.4-6.9）——
#: 默认取 6.4-6.9，界面上允许在这两个 AR 之间二选一；其余档只有一个值。
LEXILE_AR_OPTIONS: dict[str, tuple[str, ...]] = {
    "920L-1120L": ("5.6-6.3", "6.4-6.9"),
}

# 单源自证（改档位忘了改对照表 → 这里先炸，而不是运行期悄悄少一项）
assert set(LEXILE_TO_AR) == set(LEXILE_BAND_LABELS), "蓝思→AR 对照表必须覆盖全部 13 档"
assert set(LEXILE_TO_AR.values()) <= set(AR_BAND_LABELS), "对照表出现了不存在的 AR 档"
assert set(LEXILE_AR_OPTIONS) <= set(LEXILE_TO_AR), "可选 AR 的档位不在对照表里"
for _label, _opts in LEXILE_AR_OPTIONS.items():
    assert LEXILE_TO_AR[_label] in _opts, f"{_label} 的默认 AR 必须在可选项里"

#: 蓝思合理域：越界只警告不拦（表内最小 -70、最大 1120，留余量）
LEXILE_MIN_ALLOWED = -400
LEXILE_MAX_ALLOWED = 2000

_DASH_RE = re.compile(r"[–—~～]")
_LEXILE_RE = re.compile(
    r"^(?P<p1>BR|AD|GN|HL|NC|IG|NP)?(?P<n1>\d+)L?"
    r"(?:-(?P<p2>BR|AD|GN|HL|NC|IG|NP)?(?P<n2>\d+)L?)?$"
)


def clean_lexile(value: str | None) -> str:
    """蓝思原文清洗：全角→半角、去空格、连字符统一、小写 l→L、前缀大写。"""
    text = unicodedata.normalize("NFKC", value or "")
    text = _DASH_RE.sub("-", text).strip().replace(" ", "")
    return text.upper()


def parse_lexile(value: str | None) -> tuple[int, int] | None:
    """解析蓝思原文 → (min, max)；无法解析返回 None（调用方决定报错还是标 status）。"""
    text = clean_lexile(value)
    if not text:
        return None
    m = _LEXILE_RE.match(text)
    if not m:
        return None
    n1 = int(m.group("n1"))
    lo = -n1 if m.group("p1") == "BR" else n1
    n2 = m.group("n2")
    if n2 is None:
        return lo, lo
    hi = -int(n2) if m.group("p2") == "BR" else int(n2)
    if lo > hi:
        return None
    return lo, hi


def find_ar_band(value: str | None) -> tuple[Decimal, Decimal] | None:
    """按 8 档精确匹配（导入强制）；返回 (下界, 上界)。"""
    text = (value or "").strip()
    for label, lo, hi in AR_BANDS:
        if text == label:
            return lo, hi
    return None


def find_lexile_band(value: str | None) -> tuple[int, int] | None:
    """按 13 档精确匹配（导入强制）；返回 (下界, 上界)。"""
    text = clean_lexile(value)
    for label, lo, hi in LEXILE_BANDS:
        if text == label:
            return lo, hi
    return None


def effective_ar_range(
    ar_min: Decimal | float | None,
    ar_max: Decimal | float | None,
    ar_level: str | None,
) -> tuple[Decimal, Decimal] | None:
    """读时惰性兼容：有范围用范围；只有单值 `ar_level` 时按 min=max 解释（不写库）。"""
    if ar_min is not None and ar_max is not None:
        return Decimal(str(ar_min)), Decimal(str(ar_max))
    if ar_level:
        try:
            v = Decimal(str(ar_level).strip())
        except Exception:  # noqa: BLE001 — 存量脏值按“无难度”处理
            return None
        return v, v
    return None


def ar_range_label(lo: Decimal | float | None, hi: Decimal | float | None) -> str | None:
    """范围 → 展示标签（0-0.9 / 1-2.4）；缺一不可，避免显示半截。"""
    if lo is None or hi is None:
        return None
    if Decimal(str(lo)) == Decimal(str(hi)):
        return f"{Decimal(str(lo)).normalize():f}"
    return f"{Decimal(str(lo)).normalize():f}-{Decimal(str(hi)).normalize():f}"


def classify_ar_band(
    ar_min: Decimal | float | None,
    ar_max: Decimal | float | None,
    ar_level: str | None,
) -> dict:
    """AR 档位分类（Q6，单一实现）：精确档 / 建议档 / 是否不规范 / 是否完全超出档位表。

    - `exact`：书带**整段**落在某一档内（与列表筛选同一判据，改这里就是改筛选）；
    - `suggested`：跨档时与 8 档**重叠区间最大**的档（并列取档位表靠前者）；
      不猜"就近"——重叠面积为 0 时一律 `None`，由人决定；
    - `irregular`：有 AR 但无精确档（跨档或完全超出 0–6.9）；
    - `outside`：与任何一档都没有正重叠（例：7.5–8.0，比最高档还高）。
    - 没有配置任何 AR（三者皆空）→ 四项全空/False：那是「AR 待配置」，不叫"不规范"。
    """
    rng = effective_ar_range(ar_min, ar_max, ar_level)
    empty = {"exact": None, "suggested": None, "irregular": False, "outside": False}
    if rng is None:
        return empty
    lo, hi = rng

    for label, band_lo, band_hi in AR_BANDS:
        if band_lo <= lo and hi <= band_hi:
            return {**empty, "exact": label}

    best_label: str | None = None
    best_overlap = Decimal("0")
    for label, band_lo, band_hi in AR_BANDS:
        overlap = min(hi, band_hi) - max(lo, band_lo)
        if overlap > best_overlap:
            best_label, best_overlap = label, overlap
    return {
        "exact": None,
        "suggested": best_label,
        "irregular": True,
        "outside": best_label is None,
    }


def ar_band_bounds(label: str) -> tuple[Decimal, Decimal] | None:
    """档位原文 → (下界, 上界)；未知档位 None（一键修正只接受建议档，不做模糊匹配）。"""
    for band_label, lo, hi in AR_BANDS:
        if band_label == (label or "").strip():
            return lo, hi
    return None
