# tests/unit/test_batch290b_miniapp_acceptance_20261217.py — 批 290B 小程序 0.1.25 验收阻断收口
"""S600–S696 模拟审查 P1-06～P1-12 / P1-18 的**行为级**回归判据。

批 293（P2-10）：原先 21 条“源码字符串存在/包含”断言全部改为执行
`scripts/miniapp_selftest.js`（真实 require 页面/工具桩件，真跑行为），
本文件只解析其行为输出行与配置数据（`order-history.json`），不再读取 JS/WXML 源码文本。
"""

from __future__ import annotations

import json
import subprocess
from functools import lru_cache
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MINI = ROOT / "miniapp"


@lru_cache(maxsize=1)
def _selftest_output() -> str:
    proc = subprocess.run(
        ["node", "scripts/miniapp_selftest.js"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


def _ok(title: str) -> None:
    out = _selftest_output()
    assert f"✓ {title}" in out, f"行为自检缺少通过行：{title}\n{out[-2000:]}"


def test_p1_06_ticket_checked_in_hides_code_and_terminal_returns_list():
    _ok("S679 入场券已签到：checkedIn=true、清二维码且不再调出图/调亮")
    _ok("S679 入场券退款中：明确「退款审核中，入场券暂不可用」文案")
    _ok("入场券终态失效点按钮回到活动列表")


def test_p1_07_order_history_pull_down_refresh_enabled():
    cfg = json.loads((MINI / "pages/order-pkg/order-history/order-history.json").read_text("utf-8"))
    assert cfg.get("enablePullDownRefresh") is True
    _ok("S682 订单页下拉刷新结束必停动画 + enablePullDownRefresh 已开启")


def test_p1_08_quiz_empty_bank_is_not_retry_and_p1_12_answer_change_clears_key():
    _ok("S684 空题库：emptyBank 门控、loading 关闭、错误按钮执行返回")
    _ok("P1-03 同答案重复点击保留提交幂等键")
    _ok("P1-03 答案变更清空未确认的提交键")
    _ok("P2-11 测验同答案跨页重试复用同一提交幂等键")
    _ok("P2-11 改答案清空内存与持久化提交键")


def test_p1_10_demo_scope_ui_unified_across_pages():
    _ok("S600 errors 分类：demo_scope 不可重试，422 不可重试，网络/5xx/429 可重试")
    _ok("S600 订单页 demo_scope：errorIsDemo=true、统一文案、列表不渲染假 0")
    _ok("P1-04 活动列表 demo 403：活动正常渲染、我的报名单独降级不整页报错")
    _ok("P1-04 book-detail demo：进度/借阅失败显示演示提示且不标可重试")
    _ok("P1-04 quiz demo：errorIsDemo=true 隐藏重试、展示演示文案")
    _ok("P1-04 quiz-result demo：errorIsDemo + 不可重试 + loading 关闭")
    _ok("P1-04 share demo：errorIsDemo + 不可重试 + 隐藏重试")
    _ok("P1-04 ticket demo：统一演示提示、终态返回、无重试")


def test_p1_11_media_ticket_renews_and_reader_refreshes_on_error():
    _ok("S602 媒体短票成功取票后调度续票（10 分钟票提前 60s 续）")
    _ok("S602 媒体票 clear 取消续票定时器并清票")
    _ok("P0-01 onError 首次自动换票重建音频一次")
    _ok("P0-01 连续 5 次 onError 不再自动重建（每页最多 1 次）")


def test_p1_18_logout_skips_network_check():
    _ok("skipNetworkCheck：不等网络检测回调即带旧 token 发出撤销请求")


def test_p1_19_no_child_hides_decorative_headers_and_p2_19_deposit_loading_gate():
    _ok("P1-19 押金页加载中 loading=true 且不渲染假空态")
    _ok("P1-19 押金页加载完成 loading=false 并渲染流水")


if __name__ == "__main__":
    pytest.main([__file__])
