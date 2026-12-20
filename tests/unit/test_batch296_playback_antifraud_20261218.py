# tests/unit/test_batch296_playback_antifraud_20261218.py — 批 296 播放音频审查整改
"""外部第三方审查 (2026-12-18) + 甲方拍板后的回归判据：

- A-P0-01：单请求伪造整本短书 → 422 且零副作用；起播基线后 2x 两笔合法完播。
- A-P1-03：并发/乱序旧上报不得回退 last_position 或刷新 last_report_at。
- A-P1-04/A-P1-06：换音频/清音频/读路径按转码产物真源重算（finished/minutes 重算并清零）。
"""

from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.config import get_settings
from backend.database import get_session
from backend.domain.catalog.models import Book
from backend.domain.reading.models import CheckIn, ReadingProgress
from backend.domain.reading.progress_utils import recompute_progress_row
from tests.unit.helpers import mp3_bytes
from tests.unit.test_wm6_reading import _backdate, _h, _report, _setup


def _progress(client: TestClient, mini: dict, child_id: int, book_id: int) -> dict:
    r = client.get(f"/api/miniapp/books/{book_id}/progress?child_id={child_id}", headers=mini)
    assert r.status_code == 200, r.text
    return r.json()


def test_short_book_single_forged_request_rejected_without_side_effects(client: TestClient):
    """A-P0-01：36s 书裸报 [0,36] 必须 422，且无完成/打卡/进度副作用。"""
    h = _h(client)
    c, book, mini = _setup(client, h, "13981600001", "9788160000011", duration=36)

    r = _report(client, mini, c["id"], book["id"], 36, 0)
    assert r.status_code == 422, r.text
    assert "异常" in r.json()["detail"]

    view = _progress(client, mini, c["id"], book["id"])
    assert view["coverage_seconds"] == 0
    assert view["finished"] is False
    with get_session() as db:
        row = (
            db.query(ReadingProgress)
            .filter(
                ReadingProgress.child_id == c["id"],
                ReadingProgress.book_id == book["id"],
            )
            .first()
        )
        assert row is None or (row.finished == 0 and row.coverage_seconds == 0)
        assert db.query(CheckIn).filter(CheckIn.child_id == c["id"]).count() == 0


def test_short_book_baseline_then_legit_2x_two_beats_finishes(client: TestClient):
    """起播基线 + 合法 2x 两笔（10s→20s / 8s→16s）必须通过并完播/打卡。"""
    h = _h(client)
    c, book, mini = _setup(client, h, "13981600002", "9788160000028", duration=36)

    assert _report(client, mini, c["id"], book["id"], 0, 0).status_code == 200  # baseline
    _backdate(client, c["id"], book["id"], 10)
    r1 = _report(client, mini, c["id"], book["id"], 20, 0)
    assert r1.status_code == 200, r1.text
    assert r1.json()["coverage_seconds"] == 20
    assert r1.json()["finished"] is False

    _backdate(client, c["id"], book["id"], 8)
    r2 = _report(client, mini, c["id"], book["id"], 36, 20)
    assert r2.status_code == 200, r2.text
    body = r2.json()
    assert body["finished"] is True and body["just_finished"] is True, body
    assert body["reading_minutes"] == 1
    assert body["checkin"]["checked_in"] is True


def test_first_report_capped_to_one_third_without_baseline(client: TestClient):
    """无基线首笔最多 total/3；首笔后第二拍立刻再来不享额外宽限。"""
    h = _h(client)
    c, book, mini = _setup(client, h, "13981600003", "9788160000035", duration=36)

    r1 = _report(client, mini, c["id"], book["id"], 12, 0)
    assert r1.status_code == 200, r1.text
    assert r1.json()["coverage_seconds"] == 12
    assert r1.json()["finished"] is False
    # 首笔把 last_report_at 落为 now；立刻再声称 12s 覆盖超过物理可能 → 422
    r2 = _report(client, mini, c["id"], book["id"], 24, 12)
    assert r2.status_code == 422, r2.text


def test_continuity_rejects_unheard_start(client: TestClient):
    """起点越过已听最远点 → 422，未听区不得入账。"""
    h = _h(client)
    c, book, mini = _setup(client, h, "13981600004", "9788160000042", duration=600)
    assert _report(client, mini, c["id"], book["id"], 10, 0).status_code == 200
    _backdate(client, c["id"], book["id"], 5)
    r = _report(client, mini, c["id"], book["id"], 595, 590)
    assert r.status_code == 422, r.text
    assert "起点超出已听范围" in r.json()["detail"]
    view = _progress(client, mini, c["id"], book["id"])
    assert view["coverage_seconds"] == 10


def test_out_of_order_stale_report_does_not_regress_clock_or_position(client: TestClient):
    """A-P1-03：乱序旧请求到达后 last_position 不回退、last_report_at 不被刷新。"""
    h = _h(client)
    c, book, mini = _setup(client, h, "13981600005", "9788160000059", duration=600)
    assert _report(client, mini, c["id"], book["id"], 10, 0).status_code == 200
    _backdate(client, c["id"], book["id"], 10)
    assert _report(client, mini, c["id"], book["id"], 20, 10).status_code == 200
    _backdate(client, c["id"], book["id"], 10)
    assert _report(client, mini, c["id"], book["id"], 30, 20).status_code == 200

    _backdate(client, c["id"], book["id"], 1)
    with get_session() as db:
        p = (
            db.query(ReadingProgress)
            .filter(
                ReadingProgress.child_id == c["id"],
                ReadingProgress.book_id == book["id"],
                ReadingProgress.is_deleted == 0,
            )
            .first()
        )
        assert p.last_position == 30
        clock_before = p.last_report_at

    # 迟到的旧段 [0,10]：覆盖/位置都不前进 → 不得改时钟/位置
    r_stale = _report(client, mini, c["id"], book["id"], 10, 0)
    assert r_stale.status_code == 200, r_stale.text
    with get_session() as db:
        p = (
            db.query(ReadingProgress)
            .filter(
                ReadingProgress.child_id == c["id"],
                ReadingProgress.book_id == book["id"],
                ReadingProgress.is_deleted == 0,
            )
            .first()
        )
        assert p.last_position == 30, p.last_position
        assert p.last_report_at == clock_before, (p.last_report_at, clock_before)

    # 下一拍合法 2x 心跳仍可被接收（10s 墙钟覆盖 20s）
    _backdate(client, c["id"], book["id"], 10)
    r_next = _report(client, mini, c["id"], book["id"], 50, 30)
    assert r_next.status_code == 200, r_next.text


def test_upload_audio_recomputes_progress_rows(client: TestClient):
    """A-P1-04/A-P1-06：换短音频后事务内重算总时长/覆盖/位置（非等下一次心跳）。"""
    h = _h(client)
    c, book, mini = _setup(client, h, "13981600006", "9788160000066", duration=90)
    assert _report(client, mini, c["id"], book["id"], 0, 0).status_code == 200
    _backdate(client, c["id"], book["id"], 45)
    r = _report(client, mini, c["id"], book["id"], 90, 0)
    assert r.status_code == 200 and r.json()["finished"] is True, r.text

    up = client.post(
        f"/api/admin/books/{book['id']}/audio",
        files={"file": ("short.mp3", io.BytesIO(mp3_bytes(4)), "audio/mpeg")},
        headers=h,
    )
    assert up.status_code == 200, up.text
    new_dur = up.json()["audio_duration_seconds"]
    assert 0 < new_dur < 90

    view = _progress(client, mini, c["id"], book["id"])
    assert view["total_seconds"] == new_dur
    assert view["coverage_seconds"] <= new_dur
    assert view["last_position"] <= new_dur
    with get_session() as db:
        p = (
            db.query(ReadingProgress)
            .filter(
                ReadingProgress.child_id == c["id"],
                ReadingProgress.book_id == book["id"],
                ReadingProgress.is_deleted == 0,
            )
            .first()
        )
        assert p.total_seconds == new_dur
        assert p.coverage_seconds <= new_dur
        assert all(end <= new_dur for _s, end in __import__("json").loads(p.intervals))


def test_recompute_progress_row_grows_and_clears_finished():
    """时长变长（未达阈值）→ finished/minutes 清零；清音频（total=0）→ 整行归零。"""
    p = SimpleNamespace(
        total_seconds=90,
        coverage_seconds=90,
        intervals="[[0, 90]]",
        finished=1,
        finished_at=datetime.now(),
        reading_minutes=1,
        last_position=90,
    )
    assert recompute_progress_row(p, 180, 95) is True
    assert p.total_seconds == 180 and p.coverage_seconds == 90
    assert p.finished == 0 and p.finished_at is None and p.reading_minutes == 0
    assert p.last_position == 90

    assert recompute_progress_row(p, 0, 95) is True
    assert p.total_seconds == 0 and p.coverage_seconds == 0 and p.intervals == "[]"
    assert p.finished == 0 and p.last_position == 0 and p.reading_minutes == 0


def test_get_progress_read_path_normalizes_by_current_book_duration(client: TestClient):
    """未触写（例如直接改库/历史脏行）时，读路径也按当前书目时长归一展示。"""
    h = _h(client)
    c, book, mini = _setup(client, h, "13981600007", "9788160000073", duration=90)
    assert _report(client, mini, c["id"], book["id"], 30, 0).status_code == 200
    with get_session() as db:
        b = db.query(Book).filter(Book.id == book["id"]).first()
        b.audio_duration_seconds = 180
        db.commit()

    view = _progress(client, mini, c["id"], book["id"])
    assert view["total_seconds"] == 180
    assert view["coverage_seconds"] == 30
    assert view["coverage_percent"] == 16.7
    assert view["finished"] is False


def test_restore_missing_audio_zeroes_existing_progress(client: TestClient):
    """复活/恢复时音频文件丢失 → 清空音频同事务清零进度行（不留旧 finished/分母）。"""
    h = _h(client)
    c, book, mini = _setup(client, h, "13981600008", "9788160000080", duration=90)
    assert _report(client, mini, c["id"], book["id"], 0, 0).status_code == 200
    _backdate(client, c["id"], book["id"], 45)
    assert _report(client, mini, c["id"], book["id"], 90, 0).json()["finished"] is True

    with get_session() as db:
        b = db.query(Book).filter(Book.id == book["id"]).first()
        audio_rel = b.audio_path
    assert audio_rel
    audio_file = Path(get_settings().UPLOADS_DIR) / audio_rel
    audio_file.unlink()

    assert client.delete(f"/api/admin/books/{book['id']}", headers=h).status_code == 200
    r = client.post(f"/api/admin/books/{book['id']}/restore", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["audio_path"] is None

    with get_session() as db:
        p = (
            db.query(ReadingProgress)
            .filter(
                ReadingProgress.child_id == c["id"],
                ReadingProgress.book_id == book["id"],
                ReadingProgress.is_deleted == 0,
            )
            .first()
        )
        assert p.total_seconds == 0 and p.coverage_seconds == 0 and p.intervals == "[]"
        assert p.finished == 0 and p.finished_at is None
        assert p.reading_minutes == 0 and p.last_position == 0
