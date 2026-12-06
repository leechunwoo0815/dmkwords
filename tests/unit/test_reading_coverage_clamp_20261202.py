# tests/unit/test_reading_coverage_clamp_20261202.py — 覆盖率不得 >100%（生产实测 225%）
"""甲方真机：阅读页「已覆盖」显示 225%。

根因（生产数据实证）：reading_progress id=17（Captain Underpants）——
`total_seconds=40`、`coverage_seconds=90`、`intervals=[[0,90]]`。书目音频换短后，
`report_progress` 只把**分母**刷新成新时长，旧的覆盖区间仍停在 90 秒 ⇒ 90/40 = 225%。

本判据三层：
1. 纯函数 `clip_intervals` / `rescale_to_total` 把区间裁到新时长；
2. `_progress_view` 展示口径钳死 100（存量脏行读到的那一刻就不该再显示 225%）；
3. 端到端：改短书目时长后再上报，同一行被自愈成 40/40 = 100%。
"""

from datetime import datetime, timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.domain.reading.progress_utils import clip_intervals, rescale_to_total
from backend.domain.reading.service import ReadingService, coverage_percent
from tests.unit.helpers import mp3_bytes


def _view(coverage: int, total: int, intervals: str = "[[0, 90]]") -> dict:
    svc = ReadingService.__new__(ReadingService)
    p = SimpleNamespace(
        coverage_seconds=coverage,
        total_seconds=total,
        finished=1,
        last_position=17,
        intervals=intervals,
        reading_minutes=1,
    )
    return svc._progress_view(p)


def test_percent_never_exceeds_hundred():
    assert coverage_percent(90, 40) == 100.0  # 生产事故数据
    assert coverage_percent(20, 40) == 50.0
    assert coverage_percent(-5, 40) == 0.0
    assert coverage_percent(0, 0) == 0.0


def test_progress_view_clamps_coverage_and_resume():
    """存量脏行：分子钳到分母，覆盖率 100.0，续播点也不许越界。"""
    view = _view(90, 40)
    assert view["coverage_percent"] == 100.0
    assert view["coverage_seconds"] == 40
    assert view["resume_position"] == 40


def test_clip_intervals_keeps_playable_range():
    assert clip_intervals([[0, 90]], 40) == [[0, 40]]
    assert clip_intervals([[0, 30], [50, 90]], 40) == [[0, 30]]
    assert clip_intervals([[0, 90]], 0) == []
    assert clip_intervals("not-a-list", 40) == []


def test_rescale_heals_row_and_is_idempotent():
    p = SimpleNamespace(total_seconds=90, coverage_seconds=90, intervals="[[0, 90]]")
    assert rescale_to_total(p, 40) is True
    assert (p.total_seconds, p.coverage_seconds, p.intervals) == (40, 40, "[[0, 40]]")
    # 再调一次：不应再改任何东西
    assert rescale_to_total(p, 40) is False
    assert (p.total_seconds, p.coverage_seconds, p.intervals) == (40, 40, "[[0, 40]]")


# ---------- 端到端：音频换短 → 下一次上报自愈 ----------


def _admin(client: TestClient) -> dict:
    r = client.post("/api/admin/login", json={"username": "admin", "password": "dmkwords-dev-only"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _setup(client, h, phone, isbn, duration):
    from tests.unit.helpers import force_book_on

    p = client.post(
        "/api/admin/members/parents", json={"name": "家长", "phone": phone}, headers=h
    ).json()
    c = client.post(
        f"/api/admin/members/parents/{p['id']}/children", json={"name": "阅读孩"}, headers=h
    ).json()
    o = client.post(
        "/api/admin/orders", json={"child_id": c["id"], "order_type": "observation_fee"}, headers=h
    ).json()
    client.post(
        f"/api/admin/orders/{o['id']}/confirm-payment", json={"pay_method": "scan"}, headers=h
    )
    do = client.post(f"/api/admin/deposits/children/{c['id']}/orders", headers=h).json()
    client.post(
        f"/api/admin/orders/{do['order_id']}/confirm-payment",
        json={"pay_method": "scan"},
        headers=h,
    )
    book = client.post(
        "/api/admin/books",
        json={"isbn": isbn, "title": "Captain Underpants", "word_count": 2000},
        headers=h,
    ).json()
    force_book_on(client, h, book["id"])
    import io

    mp3 = mp3_bytes(2)
    client.post(
        f"/api/admin/books/{book['id']}/audio",
        files={"file": ("a.mp3", io.BytesIO(mp3), "audio/mpeg")},
        headers=h,
    )
    from backend.database import get_session
    from backend.domain.catalog.models import Book as BookModel

    with get_session() as db:
        b = db.query(BookModel).filter(BookModel.id == book["id"]).first()
        b.audio_duration_seconds = duration
        db.commit()
    r = client.post("/api/miniapp/login", json={"phone": phone, "code": "1234"})
    return c, book, {"Authorization": f"Bearer {r.json()['token']}"}


def _report(client, mini, child_id, book_id, position, session_start):
    return client.post(
        "/api/miniapp/reading/progress",
        json={
            "child_id": child_id,
            "book_id": book_id,
            "position": position,
            "session_start": session_start,
        },
        headers=mini,
    )


def _backdate(child_id: int, book_id: int, seconds: int):
    from backend.database import get_session
    from backend.domain.reading.models import ReadingProgress

    with get_session() as db:
        p = (
            db.query(ReadingProgress)
            .filter(
                ReadingProgress.child_id == child_id,
                ReadingProgress.book_id == book_id,
                ReadingProgress.is_deleted == 0,
            )
            .first()
        )
        assert p is not None
        p.last_report_at = datetime.now() - timedelta(seconds=seconds)
        db.commit()


def test_audio_shrink_heals_progress_on_next_report(client: TestClient):
    h = _admin(client)
    c, book, mini = _setup(client, h, "13800000603", "9780000000912", duration=90)

    # 听完整本 90 秒（分两拍，避开防刷速率上限）
    assert _report(client, mini, c["id"], book["id"], 30, 0).status_code == 200
    _backdate(c["id"], book["id"], 40)
    assert _report(client, mini, c["id"], book["id"], 90, 30).status_code == 200

    # 馆员把音频换成 40 秒的版本
    from backend.database import get_session
    from backend.domain.catalog.models import Book as BookModel

    with get_session() as db:
        b = db.query(BookModel).filter(BookModel.id == book["id"]).first()
        b.audio_duration_seconds = 40
        db.commit()

    # 下一次心跳：分母刷新为 40，区间必须同步裁到 40
    r = _report(client, mini, c["id"], book["id"], 10, 5)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total_seconds"] == 40
    assert body["coverage_seconds"] <= 40
    assert body["coverage_percent"] <= 100.0

    from backend.domain.reading.models import ReadingProgress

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
        assert p.coverage_seconds <= 40
        assert all(end <= 40 for _s, end in __import__("json").loads(p.intervals))

    view = client.get(
        f"/api/miniapp/books/{book['id']}/progress?child_id={c['id']}", headers=mini
    ).json()
    assert view["coverage_percent"] == 100.0
