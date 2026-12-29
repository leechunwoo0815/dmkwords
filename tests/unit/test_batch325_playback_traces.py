# tests/unit/test_batch325_playback_traces.py — 批 325 播放全流程后端诊断轨迹
"""判据（后端侧）：

1. 家长批量上报 → 逐条落 `playback_traces`（parent_id 来自 token、client_ts/received_at/
   detail/platform 正确）；重复批次按 `(parent_id, session_id, seq)` 幂等跳过；
2. 归属校验（他人孩子 422）、鉴权（无 token 401、访客 token 401）、上限校验（>50 条 422）、
   超长 detail 截断且仍是合法 JSON；
3. 管理端查询（session_id 时序正序；无 session_id 最新倒序；book_id/tag/limit 过滤）；
   鉴权：无 token 401、staff 无 `ops.view` 403、超管可取；
4. 限流预算 `(120,60)`；`playback_traces` 在 14 天清理策略、进测试清表清单。
"""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.domain.reading.models import PlaybackTrace
from backend.domain.reading.playback_trace_service import (
    PlaybackTraceService,
    compact_detail,
)


def _admin_headers(client: TestClient) -> dict:
    r = client.post("/api/admin/login", json={"username": "admin", "password": "dmkwords-dev-only"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _family(client: TestClient, h: dict, phone: str) -> tuple[dict, dict, dict]:
    parent = client.post(
        "/api/admin/members/parents", json={"name": "轨迹家长", "phone": phone}, headers=h
    )
    assert parent.status_code == 200, parent.text
    p = parent.json()
    child = client.post(
        f"/api/admin/members/parents/{p['id']}/children", json={"name": "轨迹孩"}, headers=h
    )
    assert child.status_code == 200, child.text
    login = client.post("/api/miniapp/login", json={"phone": phone, "code": "1234"})
    assert login.status_code == 200, login.text
    mini = {"Authorization": f"Bearer {login.json()['token']}"}
    return p, child.json(), mini


def _batch(session_id: str, child_id: int, *, book_id: int = 31) -> dict:
    return {
        "session_id": session_id,
        "book_id": book_id,
        "child_id": child_id,
        "platform": "ios",
        "events": [
            {
                "seq": 1,
                "ts": 1766980000123,
                "tag": "page-load",
                "detail": {"bookId": book_id, "hasChildId": True},
            },
            {
                "seq": 2,
                "ts": 1766980000456,
                "tag": "resume-starttime",
                "detail": {"target": 62, "beforeSrc": True},
            },
        ],
    }


def test_report_play_traces_ingest_dedupe_and_admin_query(client: TestClient, db):
    h = _admin_headers(client)
    parent, child, mini = _family(client, h, "13983250001")
    body = _batch("trace-325-session-001", child["id"], book_id=31)

    r = client.post("/api/miniapp/reading/play-traces", json=body, headers=mini)
    assert r.status_code == 200, r.text
    assert r.json() == {"accepted": 2, "duplicates": 0}

    db.expire_all()
    rows = (
        db.query(PlaybackTrace)
        .filter(PlaybackTrace.session_id == "trace-325-session-001")
        .order_by(PlaybackTrace.seq)
        .all()
    )
    assert len(rows) == 2
    assert rows[0].parent_id == parent["id"], "parent_id 必须来自鉴权 token"
    assert rows[0].child_id == child["id"]
    assert rows[0].book_id == 31
    assert rows[0].platform == "ios"
    assert rows[0].client_ts == 1766980000123
    assert rows[0].received_at is not None
    assert json.loads(rows[0].detail) == {"bookId": 31, "hasChildId": True}
    assert rows[1].tag == "resume-starttime"
    assert json.loads(rows[1].detail) == {"target": 62, "beforeSrc": True}

    # 同批重发：幂等跳过，不重复入库
    r2 = client.post("/api/miniapp/reading/play-traces", json=body, headers=mini)
    assert r2.status_code == 200, r2.text
    assert r2.json() == {"accepted": 0, "duplicates": 2}
    db.expire_all()
    assert (
        db.query(PlaybackTrace).filter(PlaybackTrace.session_id == "trace-325-session-001").count()
        == 2
    )

    # 管理端：session_id 过滤 → 按时序正序返回
    q = client.get(
        "/api/admin/playback-traces",
        params={"session_id": "trace-325-session-001"},
        headers=h,
    )
    assert q.status_code == 200, q.text
    items = q.json()
    assert [x["seq"] for x in items] == [1, 2]
    assert [x["tag"] for x in items] == ["page-load", "resume-starttime"]
    assert items[0]["parent_id"] == parent["id"]
    assert items[0]["platform"] == "ios"
    assert json.loads(items[1]["detail"])["target"] == 62
    assert items[0]["received_at"]

    # tag 过滤
    t = client.get(
        "/api/admin/playback-traces",
        params={"session_id": "trace-325-session-001", "tag": "resume-starttime"},
        headers=h,
    )
    assert t.status_code == 200, t.text
    assert [x["tag"] for x in t.json()] == ["resume-starttime"]


def test_play_trace_query_latest_order_and_filters(client: TestClient, db):
    h = _admin_headers(client)
    _p, child, mini = _family(client, h, "13983250002")
    for sid, book_id in (("trace-325-session-a", 41), ("trace-325-session-b", 42)):
        r = client.post(
            "/api/miniapp/reading/play-traces",
            json=_batch(sid, child["id"], book_id=book_id),
            headers=mini,
        )
        assert r.status_code == 200, r.text

    # 无 session_id：按最新写入倒序（不按 client_ts；便于取最近一次会话）
    q = client.get("/api/admin/playback-traces", params={"limit": 10}, headers=h)
    assert q.status_code == 200, q.text
    items = q.json()
    assert len(items) == 4
    assert [x["session_id"] for x in items[:2]] == ["trace-325-session-b"] * 2
    assert all(x["session_id"] == "trace-325-session-b" for x in items[:2])

    # book_id 过滤
    b = client.get("/api/admin/playback-traces", params={"book_id": 41}, headers=h)
    assert b.status_code == 200, b.text
    assert {x["book_id"] for x in b.json()} == {41}
    assert len(b.json()) == 2

    # child_id + limit 过滤
    c = client.get(
        "/api/admin/playback-traces",
        params={"child_id": child["id"], "limit": 1},
        headers=h,
    )
    assert c.status_code == 200, c.text
    assert len(c.json()) == 1


def test_play_trace_auth_ownership_and_limits(client: TestClient, db):
    h = _admin_headers(client)
    _p1, child1, mini1 = _family(client, h, "13983250003")
    p2, child2, _mini2 = _family(client, h, "13983250004")
    body = _batch("trace-325-session-auth", child1["id"])

    # 未登录 401
    assert client.post("/api/miniapp/reading/play-traces", json=body).status_code == 401

    # 访客 token 不是家长 → 401
    gh = client.post("/api/miniapp/guest/session", json={})
    assert gh.status_code == 200, gh.text
    guest_h = {"Authorization": f"Bearer {gh.json()['token']}"}
    assert (
        client.post("/api/miniapp/reading/play-traces", json=body, headers=guest_h).status_code
        == 401
    )

    # 他人孩子 → 422 孩子不存在（P0-F1）
    foreign = _batch("trace-325-session-foreign", child2["id"])
    r = client.post("/api/miniapp/reading/play-traces", json=foreign, headers=mini1)
    assert r.status_code == 422, r.text
    assert "孩子不存在" in r.text

    # 超过 50 条 → 422（Pydantic 校验）
    many = {
        "session_id": "trace-325-session-many",
        "child_id": child1["id"],
        "events": [
            {"seq": i, "ts": 1766980000000 + i, "tag": "tick", "detail": {"i": i}}
            for i in range(1, 52)
        ],
    }
    rm = client.post("/api/miniapp/reading/play-traces", json=many, headers=mini1)
    assert rm.status_code == 422, rm.text

    # 超长 detail：截断但仍是合法 JSON（避免排障脚本解析失败）
    huge = {
        "session_id": "trace-325-session-huge",
        "child_id": child1["id"],
        "events": [
            {
                "seq": 1,
                "ts": 1766980001000,
                "tag": "huge",
                "detail": {"blob": "x" * 6000},
            }
        ],
    }
    rh = client.post("/api/miniapp/reading/play-traces", json=huge, headers=mini1)
    assert rh.status_code == 200, rh.text
    db.expire_all()
    row = db.query(PlaybackTrace).filter(PlaybackTrace.session_id == "trace-325-session-huge").one()
    assert len(row.detail) <= 4000
    parsed = json.loads(row.detail)
    assert parsed["_truncated"] is True
    assert parsed["text"].startswith('{"blob":"xxx')
    assert p2["id"] != row.parent_id


def test_compact_detail_final_length_exotic_inputs():
    """批 326 P1-1：截断按最终序列化长度收敛，引号/反斜杠/控制字符/多 key 都 ≤4000。"""
    cases = [
        {"blob": '"' * 5000},
        {"blob": "\\" * 5000},
        {"blob": "\x01" * 5000},
        {f"k{i}": i for i in range(900)},
        {"blob": "中文" * 3000},
    ]
    for detail in cases:
        out = compact_detail(detail)
        assert len(out) <= 4000, len(out)
        parsed = json.loads(out)
        assert parsed["_truncated"] is True
        assert isinstance(parsed["text"], str)
    small = {"ok": True}
    assert compact_detail(small) == '{"ok":true}'


def test_play_trace_integrity_conflict_retry_is_idempotent(client: TestClient, db, monkeypatch):
    """批 326 P2-1：并发同批撞唯一索引时回滚重查补插剩余，不返回 500。"""
    h = _admin_headers(client)
    _parent, child, mini = _family(client, h, "13983250005")
    sid = "trace-326-session-race"
    first = {
        "session_id": sid,
        "book_id": 31,
        "child_id": child["id"],
        "platform": "android",
        "events": [
            {"seq": 1, "ts": 1766980000100, "tag": "page-load", "detail": {"a": 1}},
        ],
    }
    r1 = client.post("/api/miniapp/reading/play-traces", json=first, headers=mini)
    assert r1.status_code == 200, r1.text

    orig = PlaybackTraceService._existing_seqs
    calls = {"n": 0}

    def race_existing(self, parent_id, session_id, seqs):
        calls["n"] += 1
        if calls["n"] == 1:
            # 模拟两个请求都先查不到（并发窗口）：随后提交撞唯一索引
            return set()
        return orig(self, parent_id, session_id, seqs)

    monkeypatch.setattr(PlaybackTraceService, "_existing_seqs", race_existing)
    second = {
        "session_id": sid,
        "book_id": 31,
        "child_id": child["id"],
        "platform": "android",
        "events": [
            {"seq": 1, "ts": 1766980000100, "tag": "page-load", "detail": {"a": 1}},
            {"seq": 2, "ts": 1766980000200, "tag": "audio-init", "detail": {"b": 2}},
        ],
    }
    r2 = client.post("/api/miniapp/reading/play-traces", json=second, headers=mini)
    assert r2.status_code == 200, r2.text
    assert r2.json() == {"accepted": 1, "duplicates": 1}
    assert calls["n"] >= 2
    db.expire_all()
    rows = (
        db.query(PlaybackTrace)
        .filter(PlaybackTrace.session_id == sid)
        .order_by(PlaybackTrace.seq)
        .all()
    )
    assert [r.seq for r in rows] == [1, 2]


def test_play_trace_session_query_not_truncated_and_script_soft_delete(client: TestClient, db):
    """批 326 P2-2：指定 session 默认返回完整时序（>300 不再静默截断）；脚本排除软删。"""
    h = _admin_headers(client)
    parent, child, _mini = _family(client, h, "13983250006")
    sid = "trace-326-session-long"
    deleted_sid = "trace-326-session-deleted"
    now = datetime.now()
    db.add_all(
        [
            PlaybackTrace(
                parent_id=parent["id"],
                child_id=child["id"],
                book_id=31,
                session_id=sid,
                seq=i,
                client_ts=1766980000000 + i,
                tag="tick",
                detail=json.dumps({"i": i}, separators=(",", ":")),
                platform="android",
                received_at=now,
            )
            for i in range(1, 351)
        ]
        + [
            PlaybackTrace(
                parent_id=parent["id"],
                child_id=child["id"],
                book_id=31,
                session_id=deleted_sid,
                seq=1,
                client_ts=1766980000000,
                tag="tick",
                detail="{}",
                platform="android",
                received_at=now,
                is_deleted=1,
            )
        ]
    )
    db.commit()

    q = client.get("/api/admin/playback-traces", params={"session_id": sid}, headers=h)
    assert q.status_code == 200, q.text
    items = q.json()
    assert len(items) == 350
    assert [x["seq"] for x in items] == list(range(1, 351))
    latest = client.get("/api/admin/playback-traces", headers=h)
    assert latest.status_code == 200, latest.text
    assert len(latest.json()) == 300, "无 session_id 时保持最新 300 默认"

    from scripts.playback_traces import list_sessions

    args = SimpleNamespace(
        session_id=None,
        book_id=None,
        child_id=None,
        parent_id=None,
        tag=None,
        since_minutes=None,
        limit=50,
    )
    sessions = {s["session_id"] for s in list_sessions(args)}
    assert sid in sessions
    assert deleted_sid not in sessions


def test_play_trace_admin_rbac(client: TestClient):
    assert client.get("/api/admin/playback-traces").status_code == 401
    h = _admin_headers(client)
    staff_name = "trace_staff_325"
    created = client.post(
        "/api/admin/staff",
        json={
            "username": staff_name,
            "password": "staff-pass-325",
            "display_name": "轨迹专员",
            "role": "staff",
        },
        headers=h,
    )
    assert created.status_code == 200, created.text
    login = client.post(
        "/api/admin/login", json={"username": staff_name, "password": "staff-pass-325"}
    )
    assert login.status_code == 200, login.text
    staff_h = {"Authorization": f"Bearer {login.json()['token']}"}
    denied = client.get("/api/admin/playback-traces", headers=staff_h)
    assert denied.status_code == 403, denied.text
    ok = client.get("/api/admin/playback-traces", headers=h)
    assert ok.status_code == 200, ok.text
    assert ok.json() == []


def test_play_trace_rate_budget_and_retention(db):
    from backend.middleware.rate_limit import _write_budget
    from scripts.purge_soft_deleted import PURGE_POLICY, validate_policy

    assert _write_budget("/api/miniapp/reading/play-traces") == (120, 60)
    assert PURGE_POLICY["playback_traces"]["retention_days"] == 14
    assert PURGE_POLICY["playback_traces"]["time_col"] == "received_at"
    assert validate_policy(db.get_bind()) == []
