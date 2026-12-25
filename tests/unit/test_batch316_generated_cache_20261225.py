# tests/unit/test_batch316_generated_cache_20261025.py — 批 316：存量生成图旧品牌自愈
"""改品牌后，存量生成图（报告/海报/阅读圈卡片）不能继续以旧品牌常驻前端。

报告/海报由缓存版本号换名实现（见 `test_batch316_brand_rename.py`）；
本文件覆盖阅读圈大图：旧命名 `card_<type>_<tag>.jpg` 的存量帖，
读取 image 端点时按 `CARD_RENDER_VERSION` 自愈重渲并清旧文件。
"""

from __future__ import annotations

import os
import shutil
from datetime import datetime

from fastapi.testclient import TestClient

MILESTONE = "milestone"


def _h(client: TestClient) -> dict:
    r = client.post("/api/admin/login", json={"username": "admin", "password": "dmkwords-dev-only"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _db():
    from backend.database import get_session

    return get_session()


def _setup_post(client: TestClient, phone: str, child_name: str, english: str):
    h = _h(client)
    p = client.post(
        "/api/admin/members/parents", json={"name": "缓存家长", "phone": phone}, headers=h
    ).json()
    c = client.post(
        f"/api/admin/members/parents/{p['id']}/children",
        json={"name": child_name, "english_name": english},
        headers=h,
    ).json()
    o = client.post(
        "/api/admin/orders", json={"child_id": c["id"], "order_type": "observation_fee"}, headers=h
    ).json()
    client.post(
        f"/api/admin/orders/{o['id']}/confirm-payment", json={"pay_method": "scan"}, headers=h
    )
    mini = client.post("/api/miniapp/login", json={"phone": phone, "code": "1234"}).json()
    tok = mini["token"]
    from backend.domain.growth.models import MilestoneAward

    with _db() as db:
        row = MilestoneAward(child_id=c["id"], node_words=100000, awarded_at=datetime.now())
        db.add(row)
        db.commit()
        ref = row.id
    r = client.post(
        "/api/miniapp/circle/posts",
        json={"child_id": c["id"], "card_type": MILESTONE, "ref_id": ref},
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert r.status_code == 200, r.text
    return r.json()["post_id"], tok


def test_legacy_card_version_is_healed_and_old_file_removed(client: TestClient):
    """存量旧版卡片图（旧品牌）访问 image 端点 → 重渲为当前版本并删旧文件。"""
    from backend.config import get_settings
    from backend.domain.reading_circle import card_render
    from backend.domain.reading_circle.models import CirclePost

    post_id, tok = _setup_post(client, "13800000931", "缓存孩", "CacheKid")
    root = os.path.abspath(get_settings().UPLOADS_DIR)
    marker = f"card_{card_render.CARD_RENDER_VERSION}_"

    with _db() as db:
        post = db.query(CirclePost).filter(CirclePost.id == post_id).first()
        assert marker in post.image_path, f"新帖大图应含当前渲染版本：{post.image_path}"
        legacy_rel = post.image_path.replace(marker, "card_")
        assert legacy_rel != post.image_path and "card_v" not in legacy_rel
        shutil.copyfile(os.path.join(root, post.image_path), os.path.join(root, legacy_rel))
        post.image_path = legacy_rel
        db.commit()

    r = client.get(f"/api/miniapp/circle/posts/{post_id}/image", params={"token": tok})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("image/jpeg")
    with _db() as db:
        post = db.query(CirclePost).filter(CirclePost.id == post_id).first()
        assert marker in post.image_path and post.image_path != legacy_rel
        assert os.path.isfile(os.path.join(root, post.image_path))
        assert not os.path.isfile(os.path.join(root, legacy_rel)), "旧版卡片图应已清理"
        assert post.thumb_path and os.path.isfile(os.path.join(root, post.thumb_path))
