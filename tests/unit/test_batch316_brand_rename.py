# tests/unit/test_batch316_brand_rename.py — 批 316：小程序品牌更名 DmkWords → DMK Reading
"""甲方 2026-12-25 要求：小程序上所有显示 DmkWords 的品牌文案统一改为 DMK Reading。

判据：
1. 小程序可见文案文件（导航标题/登录页/隐私弹窗/首页页脚/分享标题/护照页脚/
   会员页兜底/sitemap）含 `DMK Reading` 且不再含 `DmkWords`；技术标识
   （project.config.json 的 projectname/appid、接口路径、存储 key）保持不变。
2. 后端生成并显示在小程序的品牌文案（报告图、成就卡、名片海报、晋级证书模板、
   微信支付描述 5 条、演示样张脚本）同步改为 `DMK Reading`；图片类改由
   运行时捕获 `art.sticker_text` 实际绘制文案验证（非源码文本断言）。
3. 版式安全：报告标题横幅与各页脚文本在新品牌下按实测字宽不溢出/不贴边。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[2]
MINIAPP = REPO / "miniapp"
BRAND = "DMK Reading"

#: 小程序可见品牌文案涉及文件（批 316 任务包 A 类）
MINIAPP_VISIBLE_FILES = [
    "app.json",
    "app.js",
    "sitemap.json",
    "utils/share.js",
    "pages/index/index.json",
    "pages/index/index.wxml",
    "pages/index/index.js",
    "pages/login/login.wxml",
    "pages/books/books.js",
    "pages/reading-pkg/book-detail/book-detail.js",
    "pages/circle/circle.js",
    "pages/activity-pkg/activity-list/activity-list.js",
    "pages/activity-pkg/activity-detail/activity-detail.js",
    "pages/member-pkg/profile-card/profile-card.wxml",
    "pages/member-pkg/profile-card/profile-card.js",
    "pages/member-pkg/purchase/purchase.js",
]

#: 非运行时演示样张生成脚本（生成图片会显示在小程序演示数据中，同步改名）
DEMO_SCRIPT_FILES = [
    "scripts/gen_demo_progress_report.py",
    "scripts/gen_wm15_samples.py",
]

pytestmark = pytest.mark.no_db


def _capture_stickers(monkeypatch, fn):
    """运行 fn 时捕获 `art.sticker_text` 实际绘制的文案列表。"""
    from backend.domain.reading_circle import art

    seen: list[str] = []
    orig = art.sticker_text

    def spy(cv, xy, text, *args, **kwargs):
        seen.append(str(text))
        return orig(cv, xy, text, *args, **kwargs)

    monkeypatch.setattr(art, "sticker_text", spy)
    result = fn()
    return result, seen


def test_miniapp_visible_copy_uses_dmk_reading():
    missing = []
    for rel in MINIAPP_VISIBLE_FILES:
        src = (MINIAPP / rel).read_text(encoding="utf-8")
        if "DmkWords" in src or BRAND not in src:
            missing.append(rel)
    assert missing == [], f"小程序可见文案仍含旧品牌或缺少 DMK Reading：{missing}"

    app = json.loads((REPO / "miniapp/app.json").read_text(encoding="utf-8"))
    index = json.loads((REPO / "miniapp/pages/index/index.json").read_text(encoding="utf-8"))
    assert app["window"]["navigationBarTitleText"] == BRAND
    assert index["navigationBarTitleText"] == BRAND
    login = (REPO / "miniapp/pages/login/login.wxml").read_text(encoding="utf-8")
    assert '<view class="app-name">DMK Reading</view>' in login
    idx_wxml = (REPO / "miniapp/pages/index/index.wxml").read_text(encoding="utf-8")
    assert "DMK Reading · 本店会员专属" in idx_wxml
    passport = (REPO / "miniapp/pages/member-pkg/profile-card/profile-card.wxml").read_text(
        encoding="utf-8"
    )
    assert "DMK Reading · 亲子阅读 听见成长" in passport
    app_js = (REPO / "miniapp/app.js").read_text(encoding="utf-8")
    # 批 319：自定义隐私弹窗已移除，隐私授权改由微信官方弹窗接管；不得再出现旧自绘弹窗文案
    assert "隐私保护指引" not in app_js
    assert "使用 DMK Reading 前请阅读并同意《隐私政策》" not in app_js


def test_miniapp_technical_identifiers_unchanged():
    proj = json.loads((REPO / "miniapp/project.config.json").read_text(encoding="utf-8"))
    assert proj["projectname"] == "dmkwords"
    assert proj["appid"] == "wxdec0d92e74db7f16"
    # `project.private.config.json` 是本机 gitignore 文件、不入库，CI 没有，不能作为测试前置


def test_backend_generated_copy_uses_dmk_reading():
    from backend.integrations.wechat.config import PayDescription

    assert PayDescription.ORDER_TEMPLATES == {
        1: "DMK Reading 亲子阅读活动",
        2: "DMK Reading 观察期会员服务",
        3: "DMK Reading 年度会员服务",
    }
    assert PayDescription.DEPOSIT == "DMK Reading 图书借阅押金"
    assert PayDescription.ACTIVITY == "DMK Reading 线下活动"
    offenders = []
    for rel in DEMO_SCRIPT_FILES:
        src = (REPO / rel).read_text(encoding="utf-8")
        if "DmkWords" in src or BRAND not in src:
            offenders.append(rel)
    assert offenders == [], f"演示样张脚本仍含旧品牌或缺少 DMK Reading：{offenders}"
    html = (REPO / "backend/templates/level_certificate.html").read_text(encoding="utf-8")
    assert "<title>DMK Reading 晋级证书</title>" in html
    assert "DMK Reading 英文阅读平台 · 让阅读成为习惯" in html


def test_backend_renderers_draw_dmk_reading(monkeypatch, tmp_path):
    from backend.domain.growth.report_service import paint_report
    from backend.domain.reading_circle import card_render
    from backend.domain.reading_circle import profile_service as ps

    child = SimpleNamespace(avatar="cat_sun")
    data = {
        "child_name": "小朋友007",
        "period_label": "2026-12-14 ~ 2026-12-20",
        "words": 1234,
        "total_words": 5678,
        "level": "B",
        "points_total": 100,
        "books": 3,
        "checkin_days": 5,
        "quiz_count": 4,
        "quiz_avg_percent": 88,
    }
    for kind, title in (
        ("weekly", "DMK Reading 阅读周报"),
        ("monthly", "DMK Reading 阅读月报"),
    ):
        cv, seen = _capture_stickers(monkeypatch, lambda k=kind: paint_report(data, child, k))
        assert (cv.w, cv.h) == (750, 1100)
        assert title in seen, (kind, seen)
        assert "DMK Reading 少儿英语分级阅读" in seen
        assert all("DmkWords" not in t for t in seen)

    card = {
        "card_type": "rank_top",
        "label": "周榜上榜",
        "title": "周榜上榜！",
        "value_text": "2 名",
        "value_label": "12月20日 周榜 · 480 词",
        "english_name": "小朋友003",
        "date": "2026-12-25",
    }
    (full, thumb), seen = _capture_stickers(monkeypatch, lambda: card_render.card_images(card))
    assert full.size == (750, 1180)
    assert thumb.size == (650, 650)
    assert "DMK Reading 少儿英语阅读馆" in seen
    assert all("DmkWords" not in t for t in seen)

    svc = ps.CircleProfileService(db=None)
    monkeypatch.setattr(
        svc,
        "child_profile",
        lambda c: {
            "english_name": "Tommy",
            "level": "B",
            "books": 3,
            "words_total": 1000,
            "checkin_days": 5,
            "badges": [],
        },
    )
    monkeypatch.setattr(
        ps.CircleProfileService, "_uploads_root", staticmethod(lambda: str(tmp_path))
    )
    monkeypatch.setattr(ps.CircleProfileService, "_avatar_asset", staticmethod(lambda av: None))
    monkeypatch.setattr(ps.CircleProfileService, "_badge_asset", staticmethod(lambda bid: None))
    monkeypatch.setattr(ps, "generated_jpeg_quality", lambda db: 85)
    poster_rel, seen = _capture_stickers(
        monkeypatch, lambda: svc.render_poster(SimpleNamespace(id=7, avatar="cat_sun"))
    )
    assert poster_rel.startswith("posters/poster_7_")
    assert "DMK Reading 少儿英语阅读馆" in seen
    assert all("DmkWords" not in t for t in seen)


def test_report_title_and_footer_layout_fit_new_brand():
    from backend.domain.reading_circle import art

    title_font = art.font_cn(40)
    for kind in ("阅读周报", "阅读月报"):
        width = title_font.getlength(f"{BRAND} {kind}")
        # 标题横幅 100..650（宽 550），左右各至少留 40px 内边距
        assert width <= 550 - 80, (kind, width)
    report_footer = art.font_cn(23).getlength(f"{BRAND} 少儿英语分级阅读")
    assert report_footer <= 750 - 80, report_footer
    card_footer = art.font_cn(23).getlength(f"{BRAND} 少儿英语阅读馆")
    assert card_footer <= 750 - 80, card_footer
    poster_footer = art.font_cn(26).getlength(f"{BRAND} 少儿英语阅读馆")
    # 名片海报底部横幅 48..702（宽 654），左右各至少留 40px
    assert poster_footer <= 654 - 80, poster_footer


def test_report_image_cache_busts_pre_brand_file(tmp_path, monkeypatch):
    """旧报告图缓存（改品牌前生成）不得常驻：摘要带渲染版本 → 下次生成换名并清旧文件。"""
    import hashlib
    import json

    from backend.domain.growth import report_service

    svc = report_service.ReportService(db=None)
    data = {"child_name": "小朋友007", "words": 1, "books": 1}
    child = SimpleNamespace(id=7, avatar="cat_sun")
    monkeypatch.setattr(svc, "report_data", lambda c, k: data)
    monkeypatch.setattr(report_service, "_uploads_root", lambda: str(tmp_path))

    class _FakeCv:
        def finish(self, path, quality=None):
            Path(path).write_bytes(b"new-brand-jpeg")

    monkeypatch.setattr(report_service, "paint_report", lambda d, c, k: _FakeCv())
    monkeypatch.setattr("backend.common.file_storage.generated_jpeg_quality", lambda db: 85)

    out_dir = tmp_path / "reports"
    out_dir.mkdir()
    old_digest = hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()[:10]
    old_file = out_dir / f"report_weekly_7_{old_digest}.jpg"
    old_file.write_bytes(b"old-brand-jpeg")

    rel = svc.generate_image(child, "weekly")
    assert rel.startswith("reports/report_weekly_7_")
    assert not old_file.exists(), "旧摘要报告图应被新版本替换并清理"
    assert (tmp_path / rel).read_bytes() == b"new-brand-jpeg"


def test_poster_cache_busts_pre_brand_file(monkeypatch, tmp_path):
    """旧海报缓存（改品牌前）不得常驻：内容指纹带渲染版本 → 重绘新名并清旧文件。"""
    from backend.domain.reading_circle import profile_service as ps

    svc = ps.CircleProfileService(db=None)
    monkeypatch.setattr(
        svc,
        "child_profile",
        lambda c: {
            "english_name": "Tommy",
            "level": "B",
            "books": 3,
            "words_total": 1000,
            "checkin_days": 5,
            "badges": [],
        },
    )
    monkeypatch.setattr(
        ps.CircleProfileService, "_uploads_root", staticmethod(lambda: str(tmp_path))
    )
    monkeypatch.setattr(ps.CircleProfileService, "_avatar_asset", staticmethod(lambda av: None))
    monkeypatch.setattr(ps.CircleProfileService, "_badge_asset", staticmethod(lambda bid: None))
    monkeypatch.setattr(ps, "generated_jpeg_quality", lambda db: 85)

    posters = tmp_path / "posters"
    posters.mkdir()
    stale = posters / "poster_7_legacyold.jpg"
    stale.write_bytes(b"old-brand-jpeg")
    stale_png = posters / "poster_7.png"
    stale_png.write_bytes(b"old-png")

    rel = svc.render_poster(SimpleNamespace(id=7, avatar="cat_sun"))
    assert rel.startswith("posters/poster_7_")
    assert not stale.exists() and not stale_png.exists(), "旧版海报应被清理"
    assert (tmp_path / rel).stat().st_size > 0
