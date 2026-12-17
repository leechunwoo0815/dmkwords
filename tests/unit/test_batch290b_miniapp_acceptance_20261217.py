# tests/unit/test_batch290b_miniapp_acceptance_20261217.py — 批 290B 小程序 0.1.25 验收阻断收口
"""S600–S696 模拟审查 P1-06～P1-12 / P1-18 的源码级回归判据（行为断言在 scripts/miniapp_selftest.js）。"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MINI = ROOT / "miniapp"


def _src(rel: str) -> str:
    return (MINI / rel).read_text(encoding="utf-8")


def test_p1_06_ticket_checked_in_hides_code_and_terminal_returns_list():
    js = _src("pages/activity-pkg/ticket/ticket.js")
    wxml = _src("pages/activity-pkg/ticket/ticket.wxml")
    assert "if (!e || !e.ticket_code || this.data.checkedIn) return" in js
    assert 'wx:if="{{!checkedIn}}"' in wxml
    assert "wx.reLaunch({\n        url: '/pages/activity-pkg/activity-list/activity-list'" in js
    assert "退款审核中，入场券暂不可用" in js


def test_p1_07_order_history_pull_down_refresh_enabled():
    cfg = json.loads(_src("pages/order-pkg/order-history/order-history.json"))
    js = _src("pages/order-pkg/order-history/order-history.js")
    assert cfg.get("enablePullDownRefresh") is True
    assert "onPullDownRefresh()" in js and "wx.stopPullDownRefresh()" in js


def test_p1_08_quiz_empty_bank_is_not_retry_and_p1_12_answer_change_clears_key():
    js = _src("pages/reading-pkg/quiz/quiz.js")
    wxml = _src("pages/reading-pkg/quiz/quiz.wxml")
    assert "emptyBank: true" in js
    # 批 292（P1-03）修正：只有答案真正变更才清 key；同答案重复点击保留 key
    assert "if (changed && this._submitKey) this._submitKey = null" in js
    assert (
        "title=\"{{emptyBank ? '小挑战暂未开放' : (errorIsDemo ? '演示模式' : '小挑战加载失败')}}\""
        in wxml
    )
    assert "retryText=\"{{emptyBank ? '返回' : '重试'}}\"" in wxml
    assert "该书的阅读小挑战暂未准备好，请联系馆员" in js


def test_p1_10_demo_scope_ui_unified_across_pages():
    req = _src("utils/request.js")
    assert "err403.demoScope = errCode === 'demo_scope'" in req
    assert "演示模式不展示个人阅读数据" in _src("pages/reading-pkg/reader/reader.wxml")
    assert "demoScopeBlocked: true" in _src("pages/index/index.js")
    pages = [
        "pages/order-pkg/order-history/order-history.wxml",
        "pages/reading-pkg/vocabulary/vocabulary.wxml",
        "pages/order-pkg/deposit/deposit.wxml",
        "pages/order-pkg/reservation/reservation.wxml",
        "pages/member-pkg/observation-report/observation-report.wxml",
        "pages/order-pkg/refund-apply/refund-apply.wxml",
        "pages/order-pkg/withdrawal/withdrawal.wxml",
        "pages/shelf/shelf.wxml",
        "pages/order-pkg/benefit-transfer/benefit-transfer.wxml",
        "pages/member-pkg/checkin/checkin.wxml",
        "pages/member-pkg/reading-record/reading-record.wxml",
    ]
    for rel in pages:
        text = _src(rel)
        assert "演示模式" in text, f"{rel} 缺少 demo_scope 统一文案"
        assert (
            'showRetry="{{!errorIsDemo}}"' in text
            or 'showRetry="{{!errorIsDemo && errorRetryable}}"' in text
            or 'showRetry="{{!loadErrorMsg}}"' in text
            or 'showRetry="{{!listErrorIsDemo}}"' in text
        ), f"{rel} 演示态未隐藏无效重试"
    msgs = _src("pages/order-pkg/messages/messages.wxml")
    assert "errorDetail" in msgs


def test_p1_11_media_ticket_renews_and_reader_refreshes_on_error():
    ticket = _src("utils/media-ticket.js")
    assert "_scheduleRenew(r.expires_in)" in ticket
    assert "ensure(true)" in ticket
    reader = _src("pages/reading-pkg/reader/reader.js")
    assert "mediaTicket\n          .ensure(true)" in reader
    auth = (ROOT / "admin-web/src/auth.tsx").read_text(encoding="utf-8")
    assert auth.count("await refreshMediaTicket()") == 2


def test_p1_18_logout_skips_network_check():
    req = _src("utils/request.js")
    api = _src("utils/api.js")
    assert "skipNetworkCheck" in req
    assert "req.post('/api/miniapp/logout', {}, { skipNetworkCheck: true })" in api


def test_p1_19_no_child_hides_decorative_headers_and_p2_19_deposit_loading_gate():
    assert 'class="tabs" wx:if="{{!noChild}}"' in _src(
        "pages/order-pkg/order-history/order-history.wxml"
    )
    assert 'class="report-head" wx:if="{{!noChild}}"' in _src("pages/member-pkg/report/report.wxml")
    assert 'class="obs-hero" wx:if="{{!noChild}}"' in _src(
        "pages/member-pkg/observation-report/observation-report.wxml"
    )
    assert "loading: true" in _src("pages/order-pkg/deposit/deposit.js")
    assert "!loading" in _src("pages/order-pkg/deposit/deposit.wxml")
