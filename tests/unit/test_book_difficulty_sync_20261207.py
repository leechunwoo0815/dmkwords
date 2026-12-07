# tests/unit/test_book_difficulty_sync_20261207.py — 存量书目难度标准化（批 254）
from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from backend.domain.catalog.legacy_difficulty_sync import needs_sync, target_for


def _book(**patch):
    base = dict(
        ar_min=None,
        ar_max=None,
        ar_level=None,
        lexile=None,
        lexile_min=None,
        lexile_max=None,
        lexile_status=0,
    )
    base.update(patch)
    return SimpleNamespace(**base)


def test_legacy_single_ar_maps_to_band_and_lexile():
    book = _book(ar_level="3.2")
    target = target_for(book)
    assert (target["ar_min"], target["ar_max"]) == (Decimal("2.5"), Decimal("3.5"))
    assert target["lexile"] == "510L-620L"  # 2.5-3.5 的第一个对应档
    assert target["ar_level"] is None
    assert needs_sync(book, target) is True


def test_valid_lexile_wins_and_fixes_mismatched_ar():
    # 生产 #28 的形状：蓝思 BR70L-10L（→0-0.9）却挂了 AR 1-2.4
    book = _book(
        ar_min=Decimal("1.0"),
        ar_max=Decimal("2.4"),
        lexile="BR70L-10L",
        lexile_min=-70,
        lexile_max=10,
    )
    target = target_for(book)
    assert (target["ar_min"], target["ar_max"]) == (Decimal("0.0"), Decimal("0.9"))
    assert target["lexile"] == "BR70L-10L"


def test_920_keeps_current_ar_if_it_is_one_of_two_candidates():
    book = _book(ar_min=Decimal("5.6"), ar_max=Decimal("6.3"), lexile="920L-1120L")
    target = target_for(book)
    assert (target["ar_min"], target["ar_max"]) == (Decimal("5.6"), Decimal("6.3"))


def test_both_missing_uses_mid_band():
    target = target_for(_book())
    assert (target["ar_min"], target["ar_max"]) == (Decimal("2.5"), Decimal("3.5"))
    assert target["lexile"] == "510L-620L"


def test_already_standard_is_idempotent():
    book = _book(
        ar_min=Decimal("2.5"),
        ar_max=Decimal("3.5"),
        lexile="510L-620L",
        lexile_min=510,
        lexile_max=620,
    )
    target = target_for(book)
    assert needs_sync(book, target) is False
