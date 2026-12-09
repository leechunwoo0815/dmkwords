# tests/unit/test_catalog_default_off_shelf_20261028.py — 新建书目默认下架（中心合同）
"""W8-D13（第十轮 B4，2026-10-28）：把「新建默认下架」从"4 个白名单模块各自守"提升为
**中心合同用例**。

背景：`tests/unit/conftest.py` 有一个 autouse 夹具 `books_on_shelf_by_default`，为了让
"建完立刻借"的老用例不必逐页 toggle，它把 `BookService.create_book` 包成"建完强制上架"，
并对 `_OFF_SHELF_CONTRACT_MODULES` 里的 4 个模块不生效。风险：**新模块**天然拿到"建书上架"
的改写，产品契约（新建默认下架 + 五检才可上架）只剩那 4 个模块在守。

R-30（2026-12-09）起宽松夹具已全量退役：所有模块默认就是生产语义，本用例改为
**黑盒合同 + 反向守卫**（默认值照测；并断言 conftest 不得再出现"建书即上架"补丁）。
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.unit.helpers import next_isbn


def test_new_book_defaults_off_shelf(client: TestClient, admin_headers: dict):
    resp = client.post(
        "/api/admin/books",
        json={
            "isbn": next_isbn(),
            "title": "默认下架合同书",
            "word_count": 1000,
            "copy_count": 1,
            "author": "A",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == 0, "新建书目必须默认下架（五检通过后才可上架）"


def test_shelf_autouse_fixture_has_no_module_whitelist():
    """R-30（2026-12-09）：宽松夹具的"白名单逃生口"必须不存在。

    运行时内省（不依赖源码文本）：若"建书即上架"复活，上面的黑盒合同用例
    （新建默认下架）会直接红；这里只钉住它的配套白名单不被重新引入。
    """
    from tests.unit import conftest

    assert not hasattr(conftest, "_OFF_SHELF_CONTRACT_MODULES")
