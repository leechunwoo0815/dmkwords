# tests/unit/test_p1_crud.py — P1 批次后端验收（C8 模板 / C12 员工管理 / C19 孩子资料）
"""真实 MySQL + TestClient；每项服务端行为断言，避免手工改库绕过。"""

from io import BytesIO

from fastapi.testclient import TestClient


def _h(client: TestClient, username: str = "admin") -> dict:
    r = client.post(
        "/api/admin/login", json={"username": username, "password": "dmkwords-dev-only"}
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_import_template_download(client: TestClient):
    """C8：模板接口 200 + xlsx 可读（表头与 import_books 解析列序一致）；
    且活动 sheet 仅表头+空行——把模板原样导入必须 0 成功 0 失败（防脏数据）。"""
    h = _h(client)
    r = client.get("/api/admin/books/import-template", headers=h)
    assert r.status_code == 200, r.text
    assert "spreadsheetml" in r.headers["content-type"]
    from openpyxl import load_workbook

    wb = load_workbook(BytesIO(r.content))
    ws = wb.active
    headers = [c.value for c in ws[1]]
    assert headers[0] == "ISBN"
    assert headers[1] == "书名"
    assert headers[3] == "AR范围"
    assert headers[4] == "蓝思值"
    assert headers[5] == "总词数"
    assert headers[7] == "适读阶段"
    assert headers[8] == "副本数"
    # AR/蓝思/主题/适读阶段 四列都有下拉校验（2026-12-04 起）
    dv_refs = " ".join(str(dv.sqref) for dv in ws.data_validations.dataValidation)
    for col in ("D", "E", "G", "H"):
        assert f"{col}2:" in dv_refs, (col, dv_refs)
    # 原样导入模板（非上传文件路径）-> 不产生任何数据
    resp = client.post(
        "/api/admin/books/import",
        files={"file": ("template.xlsx", BytesIO(r.content), "application/octet-stream")},
        headers=h,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success_count"] == 0, body
    assert body["failed_count"] == 0, body


def test_import_grade_whitelist(client: TestClient):
    """F1：非法适读阶段被拦截，合法阶段可正常导入。"""
    h = _h(client)
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "图书导入"
    ws.append(["ISBN", "书名*", "作者", "AR值", "词数*", "主题", "适读阶段", "副本数"])
    # 非法 grade（2026-10-15 G17 后：Excel 行必须有 ISBN——无 ISBN 只能后台单本录入，PRD §4.3）
    ws.append(["9787111111111", "坏书目", "作者", "", "100", "", "垃圾年级", "1"])
    # 合法 grade
    ws.append(["9787111111112", "好书目", "作者", "", "100", "", "7-8岁（小学低年级）", "1"])
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    r = client.post(
        "/api/admin/books/import",
        files={"file": ("grade.xlsx", buf, "application/octet-stream")},
        headers=h,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success_count"] == 1, body
    assert body["failed_count"] == 1, body
    assert any("适读阶段不在选项中" in e for e in body["errors"]), body


def test_staff_crud_permissions(client: TestClient):
    """C12：超管可建/改/禁/重置密码；staff 无权限（403）。"""
    h = _h(client)
    # staff 角色被拒绝
    hs = _h(client, "staff01")
    assert client.get("/api/admin/staff", headers=hs).status_code == 403
    # 超管创建
    r = client.post(
        "/api/admin/staff",
        json={
            "username": "staff02",
            "password": "dmkwords124",
            "display_name": "运营02",
            "role": "staff",
        },
        headers=h,
    )
    assert r.status_code == 200, r.text
    uid = r.json()["id"]
    # 新建员工可登录
    rl = client.post("/api/admin/login", json={"username": "staff02", "password": "dmkwords124"})
    assert rl.status_code == 200, rl.text
    # 重复用户名拒绝
    assert (
        client.post(
            "/api/admin/staff",
            json={
                "username": "staff02",
                "password": "dmkwords1244",
                "display_name": "重复",
                "role": "staff",
            },
            headers=h,
        ).status_code
        == 409
    )
    # 改名 + 禁用 + 密码重置
    assert (
        client.put(
            f"/api/admin/staff/{uid}", json={"display_name": "运营02改", "role": "staff"}, headers=h
        ).status_code
        == 200
    )
    assert (
        client.put(f"/api/admin/staff/{uid}/status", json={"status": 0}, headers=h).status_code
        == 200
    )
    # 禁用的员工登录被拒（403 账号已禁用）
    assert (
        client.post(
            "/api/admin/login", json={"username": "staff02", "password": "dmkwords124"}
        ).status_code
        == 403
    )
    assert (
        client.put(f"/api/admin/staff/{uid}/status", json={"status": 1}, headers=h).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/admin/staff/{uid}/reset-password",
            json={"new_password": "dmkwords125"},
            headers=h,
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/admin/login", json={"username": "staff02", "password": "dmkwords125"}
        ).status_code
        == 200
    )
    # 不能禁用自己
    me = client.get("/api/admin/me", headers=h).json()["user"]
    assert (
        client.put(f"/api/admin/staff/{me['id']}/status", json={"status": 0}, headers=h).status_code
        == 422
    )


def test_child_update_ar_only_up(client: TestClient):
    """C19：资料更新（english_name/grade/ar_level）；AR 只升不降；降级 422；审计留痕。"""
    h = _h(client)
    p = client.post(
        "/api/admin/members/parents", json={"name": "家长", "phone": "13800001401"}, headers=h
    ).json()
    c = client.post(
        f"/api/admin/members/parents/{p['id']}/children", json={"name": "AR孩"}, headers=h
    ).json()
    # 首次设置 + 年级
    r = client.put(
        f"/api/admin/members/children/{c['id']}",
        json={"english_name": "Tom", "grade": "G2", "ar_level": "3.5"},
        headers=h,
    )
    assert r.status_code == 200, r.text
    assert r.json()["english_name"] == "Tom"
    assert r.json()["ar_level"] == "3.5"
    # 上调允许
    r2 = client.put(f"/api/admin/members/children/{c['id']}", json={"ar_level": "4.0"}, headers=h)
    assert r2.status_code == 200
    assert r2.json()["ar_level"] == "4.0"
    # 下调拒绝
    r3 = client.put(f"/api/admin/members/children/{c['id']}", json={"ar_level": "3.0"}, headers=h)
    assert r3.status_code == 422
    assert "只升不降" in r3.json()["detail"]
    # 非法值拒绝
    assert (
        client.put(
            f"/api/admin/members/children/{c['id']}", json={"ar_level": "abc"}, headers=h
        ).status_code
        == 422
    )
    # 审计
    logs = client.get(
        "/api/admin/audit-logs", params={"action": "child.update_profile"}, headers=h
    ).json()
    assert logs["total"] >= 2
