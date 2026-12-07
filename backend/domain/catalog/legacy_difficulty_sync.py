# backend/domain/catalog/legacy_difficulty_sync.py — 存量书目难度标准化（2026-12-07，批 254）
"""把旧书目统一到"蓝思有效 + AR 按对照表匹配"的新标准。

背景：2026-12-04 之前入库的书只有单值 `ar_level`、没有蓝思；之后新书只选蓝思、AR 自动带入。
两种形态并存会让列表/筛选/家长端显示不一致。甲方确认**当前都是测试数据，蓝思可任意编造**，
只要与以后新增图书的规则一致即可。

规则（与 `import_service` / 管理端编辑同一套对照表）：
1. 已有**有效蓝思**（13 档之一）→ 保留蓝思；AR 取其默认对照档；
   若 `920L-1120L` 且当前 AR 已是两个候选之一，则保留当前 AR（不硬改成默认）。
2. 没有有效蓝思：
   - 有 AR（范围精确命中 8 档，或旧单值 `ar_level` 落在某档）→ 取该 AR 档，反查第一个对应蓝思档；
   - 两者都没有 → 默认 `2.5-3.5` ↔ `510L-620L`（中位档，仅用于测试数据）。
3. `ar_level` 清空（新标准不再写单值）；`lexile_status=0`；`lexile_min/max` 按档位解析。
4. 幂等：已经是标准形态的书返回 `changed=False`。

本模块只做**纯计算**（`target_for`），写库由 `scripts/sync_book_difficulty.py` 执行（默认 dry-run）。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from backend.domain.catalog.difficulty import (
    AR_BANDS,
    LEXILE_AR_OPTIONS,
    LEXILE_BANDS,
    LEXILE_TO_AR,
    clean_lexile,
    find_ar_band,
    find_lexile_band,
)

#: 两列都缺失时的兜底（测试数据；中位档）
DEFAULT_AR_BAND = "2.5-3.5"


def _ar_band_of_values(ar_min: Any, ar_max: Any) -> str | None:
    if ar_min is None or ar_max is None:
        return None
    lo, hi = Decimal(str(ar_min)), Decimal(str(ar_max))
    for label, blo, bhi in AR_BANDS:
        if lo == blo and hi == bhi:
            return label
    return None


def _ar_band_of_level(ar_level: Any) -> str | None:
    """旧单值 AR → 所属档（1.4 → 1-2.4）。落在档间空隙/非法值 → None。"""
    if ar_level is None or str(ar_level).strip() == "":
        return None
    try:
        value = Decimal(str(ar_level).strip())
    except Exception:
        return None
    for label, lo, hi in AR_BANDS:
        if lo <= value <= hi:
            return label
    return None


def _first_lexile_for_ar(ar_band: str) -> str:
    for label, _lo, _hi in LEXILE_BANDS:
        if LEXILE_TO_AR[label] == ar_band:
            return label
    return "510L-620L"  # pragma: no cover - 对照表覆盖全部 AR 档


def target_for(book: Any) -> dict:
    """返回该书的标准化目标字段（不写库）。"""
    current_lexile = clean_lexile(getattr(book, "lexile", None) or "")
    valid_lexile = find_lexile_band(current_lexile) is not None
    current_ar = _ar_band_of_values(getattr(book, "ar_min", None), getattr(book, "ar_max", None))

    if valid_lexile:
        lexile = current_lexile
        candidates = LEXILE_AR_OPTIONS.get(lexile, (LEXILE_TO_AR[lexile],))
        ar_band = current_ar if current_ar in candidates else LEXILE_TO_AR[lexile]
    else:
        ar_band = (
            current_ar or _ar_band_of_level(getattr(book, "ar_level", None)) or DEFAULT_AR_BAND
        )
        lexile = _first_lexile_for_ar(ar_band)

    ar_min, ar_max = find_ar_band(ar_band)
    lexile_min, lexile_max = find_lexile_band(lexile)
    return {
        "ar_min": ar_min,
        "ar_max": ar_max,
        "ar_level": None,
        "lexile": lexile,
        "lexile_min": lexile_min,
        "lexile_max": lexile_max,
        "lexile_status": 0,
    }


def needs_sync(book: Any, target: dict) -> bool:
    def same(field: str) -> bool:
        old = getattr(book, field, None)
        new = target[field]
        if field in ("ar_min", "ar_max", "lexile_min", "lexile_max"):
            if old is None or new is None:
                return old is None and new is None
            return Decimal(str(old)) == Decimal(str(new))
        return old == new

    return not all(same(f) for f in target)
