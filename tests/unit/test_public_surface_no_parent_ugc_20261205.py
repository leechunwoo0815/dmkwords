# tests/unit/test_public_surface_no_parent_ugc_20261205.py — B-12（P3）内容安全入口判据
"""专家 2026-12-05 更正：B-12 当前**不构成必须接 `msgSecCheck` 的强合规场景**（无公开 UGC），
唯一有价值的是把「公开面无家长自由文本」钉成**可机械核验**的判据——防止以后加评论、
自定义昵称、家长传图时没人记得接内容安全。

本文件只钉**入口面**（这类风险唯一会悄悄回来的方式），不试图证明后端没有 UGC：
1. 小程序里每个 `<textarea>` / `<input>` 都必须**登记**（路径 → 谁看得见、会不会上屏）；
2. 登记不得过期（文件存在、控件仍在、理由非空）；
3. 家长侧**零上传**（`chooseImage/chooseMedia/uploadFile`），阅读圈公开面**零自由文本**。

新增一个未登记输入框、或给公开页加评论框，都会直接红——逼开发者先回答"这段文本谁会看见"。
"""

from __future__ import annotations

from pathlib import Path

MINIAPP = Path("miniapp")

#: 自由文本（多行）：家长填写，但**仅馆员在管理端可见**，不在任何公开面渲染
TEXTAREA_ALLOWED: dict[str, str] = {
    "miniapp/pages/order-pkg/withdrawal/withdrawal.wxml": "退会原因：家长填写，仅管理端馆员可见（不公开）",
    "miniapp/pages/order-pkg/refund-apply/refund-apply.wxml": "退款申请原因：家长填写，仅管理端馆员可见（不公开）",
}

#: 单行输入：查询/身份输入，不上屏、不落展示字段
INPUT_ALLOWED: dict[str, str] = {
    "miniapp/pages/login/login.wxml": "手机号/验证码：身份输入，不上屏",
    "miniapp/pages/books/books.wxml": "书城搜索框：查询输入，不落展示字段",
    "miniapp/pages/reading-pkg/reader/reader.wxml": "查词框：查询输入，不落展示字段",
}

#: 家长侧上传能力（图片/语音/任意文件）：目前为零；出现即需先接 mediaCheckAsync
UPLOAD_TOKENS = ("chooseImage", "chooseMedia", "uploadFile")

#: 其他家长可见的公开面目录（目前只有阅读圈）
PUBLIC_FEED_DIRS = ("miniapp/pages/circle",)


def _wxml_files() -> list[Path]:
    return sorted(MINIAPP.rglob("*.wxml"))


def _js_files() -> list[Path]:
    return sorted(MINIAPP.rglob("*.js"))


def _rel(path: Path) -> str:
    return path.as_posix()


def test_every_free_text_input_is_registered():
    """出现未登记的 textarea/input = 红：先回答"会不会上屏、谁能看见"。"""
    unregistered: list[str] = []
    for path in _wxml_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        rel = _rel(path)
        if "<textarea" in text and rel not in TEXTAREA_ALLOWED:
            unregistered.append(f"{rel}（textarea）")
        if "<input" in text and rel not in INPUT_ALLOWED:
            unregistered.append(f"{rel}（input）")
    assert not unregistered, (
        "发现未登记的自由文本入口（请先判断是否公开可见，再更新本文件登记表并补 docs/22）：\n"
        + "\n".join(unregistered)
    )


def test_registry_is_not_stale():
    """登记表不得过期：文件要存在、控件仍在、理由非空。

    说明：这是**跨制品文本判据**（小程序 wxml 没有 Python 运行时，只能读文本），
    已在 `scripts/check_fake_assertions.py` 的 `miniapp/` 前缀下登记为合法弱证据；
    这里把"读到的文本"再派生一步成布尔表，只为让路径判定可静态归属（不是绕过判据）。
    """
    for rel, reason in {**TEXTAREA_ALLOWED, **INPUT_ALLOWED}.items():
        path = Path(rel)
        assert path.is_file(), f"登记的文件不存在：{rel}"
        text = path.read_text(encoding="utf-8", errors="replace")
        has = {"textarea": "<textarea" in text, "input": "<input" in text}
        expected = "textarea" if rel in TEXTAREA_ALLOWED else "input"
        assert has[expected], f"登记过期：{rel} 已没有 <{expected}>"
        assert reason.strip(), f"{rel} 的登记理由为空"


def test_miniapp_has_zero_parent_upload():
    """家长端不许有上传能力（有的话必须先接 mediaCheckAsync + 留证）。"""
    hits: list[str] = []
    for path in _js_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        for token in UPLOAD_TOKENS:
            if token in text:
                hits.append(f"{_rel(path)} :: {token}")
    assert not hits, "小程序出现上传调用，先接内容安全再接功能：\n" + "\n".join(hits)


def test_public_feed_pages_have_no_free_text():
    """阅读圈等"其他家长可见"的页面不许有自由文本入口。"""
    offenders: list[str] = []
    for base in PUBLIC_FEED_DIRS:
        for path in Path(base).rglob("*.wxml"):
            text = path.read_text(encoding="utf-8", errors="replace")
            if "<textarea" in text or "<input" in text:
                offenders.append(_rel(path))
    assert not offenders, "公开面出现自由文本入口（需先接内容安全）：" + ", ".join(offenders)


def test_free_text_allowed_only_in_staff_visible_applications():
    """当前允许的两处 textarea 只应是退会/退款原因（仅馆员可见）——路径与用途一起钉住。"""
    assert set(TEXTAREA_ALLOWED) == {
        "miniapp/pages/order-pkg/withdrawal/withdrawal.wxml",
        "miniapp/pages/order-pkg/refund-apply/refund-apply.wxml",
    }
