# tests/unit/test_batch297_playback_governance_20261220.py — 批 297 播放审查余项与治理收口
"""回归判据（甲方 2026-12-20 拍板）：

- A-P2-02：`reading_progress.last_report_at` 升 DATETIME(3)，合法 2x 边界不再被秒级舍入误拒；
- A-P2-03：进度上报端点专属 120/min 预算（其它写端点仍 60/min）；
- 安全 P2：音频流 200 与 Range 206 响应均带 `Cache-Control: private, no-store`；
- G6：完播显示 100% 但覆盖秒数保留实际值；`reading_minutes=max(1,total//60)`；
- 存量脏进度脚本：dry-run 不写、apply 前备份、重算清零、rollback 完整还原；
- app.json 移除 `requiredBackgroundModes`（与 PRD §十三.11 本期不做后台播放一致）。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.config import get_settings
from backend.database import get_session
from backend.domain.catalog.models import Book
from backend.domain.reading import records_api
from backend.domain.reading.models import ReadingProgress
from backend.domain.reading.progress_utils import recompute_progress_row
from scripts.repair_reading_progress_recompute import (
    apply_plan,
    collect_plan,
    rollback_from_backup,
)
from tests.unit.test_wm6_reading import _backdate, _h, _report, _setup

ROOT = Path(__file__).resolve().parents[2]


def _progress(client: TestClient, mini: dict, child_id: int, book_id: int) -> dict:
    r = client.get(f"/api/miniapp/books/{book_id}/progress?child_id={child_id}", headers=mini)
    assert r.status_code == 200, r.text
    return r.json()


def _row(db, child_id: int, book_id: int) -> ReadingProgress:
    row = (
        db.query(ReadingProgress)
        .filter(
            ReadingProgress.child_id == child_id,
            ReadingProgress.book_id == book_id,
            ReadingProgress.is_deleted == 0,
        )
        .first()
    )
    assert row is not None
    return row


def test_last_report_at_column_is_millisecond_precision():
    """A-P2-02：列必须是 DATETIME(3)（毫秒精度），否则秒级舍入仍会误拒合法 2x 边界。"""
    from sqlalchemy import text

    from backend.database import engine

    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT COLUMN_TYPE, DATETIME_PRECISION FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'reading_progress' "
                "AND COLUMN_NAME = 'last_report_at'"
            )
        ).first()
    assert row is not None
    column_type, precision = row
    assert "datetime(3)" in str(column_type).lower(), column_type
    assert int(precision or 0) == 3, precision


def test_legit_2x_boundary_survives_and_keeps_millisecond_timestamp(client: TestClient):
    """A-P2-02：基线后 8.4s 墙钟覆盖 20s（2x 合法边界）必须通过，且存储保留毫秒。"""
    h = _h(client)
    c, book, mini = _setup(client, h, "13981700001", "9788170000018", duration=100)
    assert _report(client, mini, c["id"], book["id"], 0, 0).status_code == 200  # 基线

    exact = datetime(2026, 12, 20, 10, 0, 0, 123000)
    with get_session() as db:
        p = _row(db, c["id"], book["id"])
        p.last_report_at = exact
        db.commit()
    with get_session() as db:
        stored = _row(db, c["id"], book["id"]).last_report_at
        assert stored == exact and stored.microsecond == 123000

    boundary = datetime.now().replace(
        microsecond=(datetime.now().microsecond // 1000) * 1000
    ) - timedelta(seconds=8, milliseconds=400)
    with get_session() as db:
        p = _row(db, c["id"], book["id"])
        p.last_report_at = boundary
        db.commit()

    r = _report(client, mini, c["id"], book["id"], 20, 0)
    assert r.status_code == 200, r.text
    assert r.json()["coverage_seconds"] == 20
    with get_session() as db:
        after = _row(db, c["id"], book["id"])
        assert after.last_report_at is not None
        # 毫秒精度可往返（若为 DATETIME(0)，上面的 exact 会丢 123000 微秒）
        assert after.last_report_at.microsecond % 1000 == 0
        assert after.last_report_at > boundary


def test_rate_limit_budget_progress_120_others_default():
    """A-P2-03：进度上报端点专属 120/min；其它写端点仍走配置默认（60/min）。"""
    from backend.middleware.rate_limit import _write_budget

    assert _write_budget("/api/miniapp/reading/progress") == (120, 60)
    expected = int(getattr(get_settings(), "RATE_LIMIT_WRITE_PER_MINUTE", 60))
    assert _write_budget("/api/miniapp/orders") == (expected, 60)
    assert expected == 60


def test_audio_stream_cache_control_private_no_store_200_and_206(client: TestClient):
    """安全 P2：音频流完整 200 与 Range 206 都必须带 private, no-store。"""
    h = _h(client)
    _c, book, mini = _setup(client, h, "13981700002", "9788170000025", duration=90)
    token = mini["Authorization"].split()[1]
    url = f"/api/miniapp/books/{book['id']}/audio"
    full = client.get(url, params={"child_id": _c["id"], "token": token})
    assert full.status_code == 200, full.text
    assert full.headers.get("content-type", "").startswith("audio/mpeg")
    assert full.headers.get("cache-control") == "private, no-store", dict(full.headers)

    part = client.get(
        url,
        params={"child_id": _c["id"], "token": token},
        headers={"Range": "bytes=0-15"},
    )
    assert part.status_code == 206, part.text
    assert part.headers.get("cache-control") == "private, no-store", dict(part.headers)


def test_g6_finish_shows_100_but_coverage_not_filled(client: TestClient):
    """G6：95% 完播 → 展示 100%，但 DB coverage 保留 95；reading_minutes=floor/1 口径。"""
    h = _h(client)
    c, book, mini = _setup(client, h, "13981700003", "9788170000032", duration=100)
    assert _report(client, mini, c["id"], book["id"], 0, 0).status_code == 200
    _backdate(client, c["id"], book["id"], 45)
    r = _report(client, mini, c["id"], book["id"], 95, 0)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["finished"] is True
    assert body["coverage_seconds"] == 95
    assert body["total_seconds"] == 100
    assert body["coverage_percent"] == 100.0
    assert body["reading_minutes"] == 1

    view = _progress(client, mini, c["id"], book["id"])
    assert view["coverage_percent"] == 100.0 and view["coverage_seconds"] == 95

    with get_session() as db:
        row = _row(db, c["id"], book["id"])
        assert row.coverage_seconds == 95 and row.total_seconds == 100
        assert row.finished == 1 and row.reading_minutes == 1
        records = records_api.list_records(db, c["id"], page=1, page_size=20)
    rec = next(item for item in records if item["book_id"] == book["id"])
    assert rec["finished"] is True and rec["progress_percent"] == 100
    assert rec["reading_minutes"] == 1


def test_g6_floor_minutes_no_coverage_fill_for_120s():
    """G6 纯函数：120s 未满覆盖但过 95 线 → minutes=2，覆盖保持实际值不补写。"""
    p = SimpleNamespace(
        total_seconds=120,
        coverage_seconds=114,
        intervals="[[0, 114]]",
        finished=0,
        finished_at=None,
        last_position=114,
        reading_minutes=0,
    )
    assert recompute_progress_row(p, 120, 95, now=datetime(2026, 12, 20, 10, 0, 0)) is True
    assert p.finished == 1 and p.reading_minutes == 2
    assert p.coverage_seconds == 114 and p.intervals == "[[0, 114]]"
    assert p.total_seconds == 120


def test_recompute_progress_row_clears_stale_finished_at():
    """批 298（专家复查）：finished=0 残留 finished_at 必须清；0→1 用 now 不继承旧值。"""
    stale = datetime(2026, 12, 1, 9, 0, 0)
    now = datetime(2026, 12, 20, 10, 0, 0)

    def row(total, cov, finished, finished_at, minutes=0):
        return SimpleNamespace(
            total_seconds=total,
            coverage_seconds=cov,
            intervals=f"[[0, {cov}]]",
            finished=finished,
            finished_at=finished_at,
            last_position=cov,
            reading_minutes=minutes,
        )

    p1 = row(180, 90, 0, stale)
    assert recompute_progress_row(p1, 180, 95, now=now) is True
    assert p1.finished == 0 and p1.finished_at is None and p1.reading_minutes == 0

    p2 = row(0, 0, 0, stale)
    assert recompute_progress_row(p2, 0, 95, now=now) is True
    assert p2.finished_at is None

    p3 = row(100, 95, 0, stale)
    assert recompute_progress_row(p3, 100, 95, now=now) is True
    assert p3.finished == 1 and p3.finished_at == now

    orig = datetime(2026, 12, 5, 8, 0, 0)
    p4 = row(100, 95, 1, orig, minutes=1)
    assert recompute_progress_row(p4, 100, 95, now=now) is False
    assert p4.finished == 1 and p4.finished_at == orig


def test_dirty_progress_script_dry_run_apply_and_rollback(client: TestClient, tmp_path):
    """存量脏进度脚本：dry-run 不改、apply 前落备份、重算清零、回滚完整还原、幂等。"""
    h = _h(client)
    c, book, _mini = _setup(client, h, "13981700004", "9788170000049", duration=90)
    with get_session() as db:
        # 历史旧行：按 90s 记已完成，但书目当前时长已是 180s（存量脏态）
        finished_at = datetime.now().replace(microsecond=0)
        db.add(
            ReadingProgress(
                child_id=c["id"],
                book_id=book["id"],
                intervals="[[0, 90]]",
                coverage_seconds=90,
                total_seconds=90,
                finished=1,
                finished_at=finished_at,
                last_position=90,
                reading_minutes=1,
                is_deleted=0,
            )
        )
        b = db.query(Book).filter(Book.id == book["id"]).first()
        b.audio_duration_seconds = 180
        db.commit()

    # dry-run（只收集，不写库）
    with get_session() as db:
        plan = collect_plan(db, book_id=book["id"], threshold=95)
        row = _row(db, c["id"], book["id"])
        assert len(plan) == 1
        assert "finished" in plan[0]["changed_fields"]
        assert plan[0]["before"]["finished"] == 1 and plan[0]["after"]["finished"] == 0
        assert row.finished == 1 and row.total_seconds == 90 and row.finished_at is not None

    backup = tmp_path / "recompute-backup.json"
    with get_session() as db:
        plan2 = collect_plan(db, book_id=book["id"], threshold=95)
        changed = apply_plan(db, plan2, backup, threshold=95)
        db.commit()
        assert changed == 1
        row = _row(db, c["id"], book["id"])
        assert row.total_seconds == 180 and row.coverage_seconds == 90
        assert row.finished == 0 and row.finished_at is None and row.reading_minutes == 0
        assert row.last_position == 90
        # 幂等：应用后再次盘点无差异
        assert collect_plan(db, book_id=book["id"], threshold=95) == []

    payload = json.loads(backup.read_text("utf-8"))
    assert payload["row_count"] == 1 and payload["rows"][0]["finished"] == 1
    assert payload["rows"][0]["finished_at"] == finished_at.isoformat(sep=" ")

    with get_session() as db:
        restored = rollback_from_backup(db, backup)
        db.commit()
        assert restored == 1
        row = _row(db, c["id"], book["id"])
        assert row.total_seconds == 90 and row.coverage_seconds == 90
        assert row.finished == 1 and row.reading_minutes == 1
        assert row.finished_at == finished_at


def test_miniapp_app_json_removed_required_background_modes():
    """A-P2-07：与 PRD §十三.11 对齐，app.json 不再声明后台音频模式。"""
    cfg = json.loads((ROOT / "miniapp" / "app.json").read_text("utf-8"))
    assert "requiredBackgroundModes" not in cfg
    assert cfg.get("style") == "v2"


def test_image_partial_response_gets_private_no_store():
    """安全 P2：任意媒体 206 分片响应同样不得无缓存头（统一 private, no-store）。"""
    from starlette.applications import Starlette
    from starlette.responses import Response
    from starlette.routing import Route

    from backend.middleware.media_cache import MediaCacheMiddleware

    async def image_206(request):
        return Response(content=b"jpeg", media_type="image/jpeg", status_code=206)

    app = Starlette(routes=[Route("/img", image_206)])
    app.add_middleware(MediaCacheMiddleware)
    resp = TestClient(app).get("/img")
    assert resp.status_code == 206
    assert resp.headers.get("cache-control") == "private, no-store", dict(resp.headers)


def test_dirty_infinity_nan_intervals_never_raise():
    """第三轮专家复查 P2：JSON Infinity/NaN 脏区间不得让最远点/合并路径 500。"""
    from backend.domain.reading.progress_utils import merge_intervals
    from backend.domain.reading.service import ReadingService

    assert ReadingService._covered_end("[[0, Infinity]]") == 0
    assert ReadingService._covered_end("[[0, 12], [0, Infinity], [0, NaN]]") == 12
    assert ReadingService._covered_end_segments([[0, 12], [0, float("inf")]]) == 12
    assert merge_intervals([[0, 12], [0, float("inf")], [0, float("nan")]], [12, 20]) == [[0, 20]]
