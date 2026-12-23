# tests/unit/test_b5_8b_admin_response_models_20261130.py — B5-8b 管理端响应契约机械判据
"""B5-8b：`/api/admin/**` 的 200 响应从 `{}`（= `unknown`）收敛成**有形状的响应模型**。

为什么必须机器判：契约快照"看起来完整"（每个端点都在 paths 里）与"有形状"是两件事——
改造前有 **76 个**管理端端点的 200 schema 是空对象，`schema.d.ts` 对它们只能生成 `unknown`，
`request<T>` 的类型参数等于摆设。补完模型后如果只靠人眼，下一次加端点又会静默回到 `unknown`；
更糟的是"把端点塞进豁免清单"这条绕过路径看起来像在收敛。

本文件钉五件事：
  ① 主判据为零违例（全部覆盖或豁免）——判据实现只有一处
     （`scripts/check_admin_response_models.find_violations`，测试不自算，避免同一口径两份代码）；
  ② 豁免清单每条都有**非空理由**（二进制端点必须逐条说明，不许"集体豁免"）；
  ③ 改造前那 76 个端点**一个都不许回到 `unknown`**（固定快照对比，不是"当前有多少有模型"）；
  ④ 其中被豁免的恰好是**二进制/文件流那 14 条**（多一条 = 有端点借豁免蒙混，少一条 = 端点被删）；
  ⑤ 注入一个假端点（临时快照，经 `--spec` 传入 CLI）必须判红——防"判据永远绿"。

只读：不改仓库里的 `docs/api/openapi.json`，注入样本写临时目录。
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:  # `pytest` 与 `python -m pytest` 两种跑法都要能 import
    sys.path.insert(0, str(ROOT))

from scripts import check_admin_response_models as checker  # noqa: E402

# 纯静态判据：不碰数据库 → 跳过 clean_db 重置（2026-12-03 门禁提速）
pytestmark = pytest.mark.no_db

SNAPSHOT = ROOT / "docs" / "api" / "openapi.json"
CHECKER = ROOT / "scripts" / "check_admin_response_models.py"

#: 改造前（B5-8b 起点）200 响应为 `{}` 的管理端操作——**固定快照**，只许变好不许变回去。
#: 键形 = `"METHOD 路径"`，路径与 OpenAPI 快照一致（含 `{path}` 占位符）。
EMPTY_AT_BASELINE: tuple[str, ...] = (
    "GET /api/admin/activities",
    "POST /api/admin/activities",
    "GET /api/admin/activities/{activity_id}",
    "PUT /api/admin/activities/{activity_id}",
    "POST /api/admin/activities/{activity_id}/cancel",
    "POST /api/admin/activities/{activity_id}/cover",
    "GET /api/admin/activities/{activity_id}/cover-media",
    "PUT /api/admin/activities/{activity_id}/detail-blocks",
    "GET /api/admin/activities/{activity_id}/detail-image",
    "POST /api/admin/activities/{activity_id}/detail-images",
    "GET /api/admin/activities/{activity_id}/enrollments",
    "GET /api/admin/activity-refunds",
    "POST /api/admin/activity-refunds/{enrollment_id}/review",
    "POST /api/admin/activity-signin",
    "GET /api/admin/admin-notifications",
    "POST /api/admin/admin-notifications/{notification_id}/handle",
    "GET /api/admin/audit-logs/export",
    "POST /api/admin/books/batch-delete",
    "POST /api/admin/books/batch-toggle-status",
    "GET /api/admin/books/import-template",
    "GET /api/admin/books/export",
    "DELETE /api/admin/books/{book_id}",
    "GET /api/admin/books/{book_id}/audio-media",
    "GET /api/admin/books/{book_id}/cover-media",
    "GET /api/admin/children/{child_id}/growth",
    "POST /api/admin/children/{child_id}/milestones/check",
    "GET /api/admin/children/{child_id}/observation-images/{path}",
    "GET /api/admin/children/{child_id}/observation-reports",
    "POST /api/admin/children/{child_id}/observation-reports",
    "POST /api/admin/children/{child_id}/points/adjust",
    "POST /api/admin/children/{child_id}/reports/{kind}/generate",
    "GET /api/admin/circle/card-types",
    "GET /api/admin/circle/overview",
    "GET /api/admin/circle/posts",
    "GET /api/admin/orders/export",
    "GET /api/admin/members/children/incomplete/export",
    "DELETE /api/admin/circle/posts/{post_id}",
    "DELETE /api/admin/circle/posts/{post_id}/admin-like",
    "POST /api/admin/circle/posts/{post_id}/admin-like",
    "GET /api/admin/circle/posts/{post_id}/image",
    "DELETE /api/admin/circle/posts/{post_id}/pin",
    "POST /api/admin/circle/posts/{post_id}/pin",
    "GET /api/admin/circle/unliked-count",
    "GET /api/admin/circulation/records/export",
    "POST /api/admin/copies/{copy_id}/report-damage",
    "GET /api/admin/dashboard/export",
    "GET /api/admin/dead-letters",
    "POST /api/admin/dead-letters/{dead_letter_id}/handle",
    "POST /api/admin/deposits/children/{child_id}/orders",
    "POST /api/admin/deposits/children/{child_id}/supplement-orders",
    "POST /api/admin/growth/levels/recalc",
    "DELETE /api/admin/members/children/{child_id}",
    "GET /api/admin/members/orders/{order_id}/voucher-image",
    "DELETE /api/admin/members/parents/{parent_id}",
    "GET /api/admin/notifications",
    "GET /api/admin/notifications/export",
    "POST /api/admin/notifications/{notification_id}/read-status",
    "GET /api/admin/orders/counts",
    "POST /api/admin/orders/{order_id}/refund",
    "GET /api/admin/payments/reconciliations/export.csv",
    "POST /api/admin/payments/simulate-callback",
    "DELETE /api/admin/questions/{question_id}",
    "POST /api/admin/quiz/attempts/reset",
    "GET /api/admin/refund-center/counts",
    "GET /api/admin/refund-requests",
    "POST /api/admin/refund-requests/{request_id}/execute",
    "POST /api/admin/refund-requests/{request_id}/query-gateway",
    "POST /api/admin/refund-requests/{request_id}/review",
    "POST /api/admin/staff/{user_id}/reset-password",
    "GET /api/admin/tasks",
    "GET /api/admin/tasks/runs",
    "POST /api/admin/tasks/{task_name}/run",
    "GET /api/admin/todo-counts",
    "GET /api/admin/transfers",
    "POST /api/admin/transfers/{request_id}/review",
    "GET /api/admin/uploads/{path}",
    "GET /api/admin/media/file",
    "GET /api/admin/withdrawals",
    "POST /api/admin/withdrawals/{request_id}/review",
    "GET /api/admin/withdrawals/{request_id}/settle-preview",
)

#: 基线里应当**已经补上模型**的条数下界（76 - 14 条二进制豁免 = 62），留 0 余量：
#: 少一条就说明有端点回到了 `{}` 或被人挪进豁免清单。
MIN_FILLED = 62

#: 基线之后新增的二进制下载端点（新端点必须显式登记，不能悄悄混进豁免清单）。
POST_BASELINE_BINARY_EXEMPTIONS: frozenset[str] = frozenset(
    {
        "GET /api/admin/deposits/ledgers/export",  # 批 289：押金台账 xlsx 双表导出
        "GET /api/admin/activity-series/{series_id}/cover-media",  # 批 308：常驻活动封面预览字节流
    }
)


def _spec() -> dict:
    return json.loads(SNAPSHOT.read_text(encoding="utf-8"))


def test_admin_response_models_have_no_violations() -> None:
    """① 主判据：全部 `/api/admin/**` 要么有真形状 schema，要么在豁免清单并写了理由。"""
    spec = _spec()
    assert checker.find_violations(spec) == []
    assert checker.stale_exemptions(spec) == []


def test_every_exemption_has_a_non_empty_reason() -> None:
    """② 豁免 = 二进制/文件流，不是免检通道：每条必须写清"为什么不能是 JSON 模型"。"""
    assert checker.BINARY_EXEMPTIONS, "豁免清单为空——二进制端点会被当成缺模型判红"
    for key, reason in checker.BINARY_EXEMPTIONS.items():
        assert reason.strip(), f"{key} 豁免没写理由"
        assert key.startswith(("GET ", "POST ")), f"{key} 键形应为 'METHOD 路径'"


def test_baseline_endpoints_are_filled_not_silently_exempted() -> None:
    """③④ 固定快照对比：76 条不许回到 `{}`；被豁免的必须恰好是那 14 条二进制端点。"""
    spec = _spec()
    present = {f"{m} {p}": op for m, p, op in checker.iter_admin_ops(spec)}
    missing_from_spec = [k for k in EMPTY_AT_BASELINE if k not in present]
    assert missing_from_spec == [], f"基线端点从契约里消失了：{missing_from_spec}"

    still_unknown = [k for k in EMPTY_AT_BASELINE if not checker.json_schema_shape(present[k])[0]]
    exempted = [k for k in still_unknown if k in checker.BINARY_EXEMPTIONS]
    unexempted = [k for k in still_unknown if k not in checker.BINARY_EXEMPTIONS]
    assert unexempted == [], f"这些端点回到了 unknown 且没有豁免理由：{unexempted}"

    filled = len(EMPTY_AT_BASELINE) - len(still_unknown)
    assert filled >= MIN_FILLED, f"补上模型的端点数 {filled} < {MIN_FILLED}（有端点被塞进豁免清单）"

    # 基线内豁免集合必须与基线里的二进制端点集合**完全一致**：多一个 = 借豁免蒙混；
    # 少一个 = 端点被删（应显式改基线，而不是让它静默消失）。基线后新增的二进制端点
    # 必须登记进 POST_BASELINE_BINARY_EXEMPTIONS（显式变更，不静默扩大）。
    baseline_binary = {k for k in checker.BINARY_EXEMPTIONS if k in EMPTY_AT_BASELINE}
    assert set(exempted) == baseline_binary, (
        "豁免清单与基线二进制端点不一致："
        f"多出 {sorted(baseline_binary - set(exempted))}，"
        f"缺少 {sorted(set(exempted) - baseline_binary)}"
    )
    assert set(checker.BINARY_EXEMPTIONS) - set(EMPTY_AT_BASELINE) == set(
        POST_BASELINE_BINARY_EXEMPTIONS
    ), "基线后新增的二进制豁免未登记（或登记已过期）"


def test_injected_fake_endpoint_is_flagged_red() -> None:
    """⑤ 注入假端点（临时快照 + `--spec`）→ 脚本必须 exit 1 且点名该端点。

    **不改仓库快照**：注入样本写临时目录，跑的是真实 CLI（同时覆盖参数解析与退出码，
    只测 `find_violations` 会漏掉"main 忘记调用判据"这种改坏方式）。
    """
    spec = _spec()
    fake = "/api/admin/_injected_b5_8b_probe"
    spec["paths"][fake] = {
        "post": {"responses": {"200": {"content": {"application/json": {"schema": {}}}}}}
    }
    baseline_exit = subprocess.run(
        [sys.executable, str(CHECKER)],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=120,
    )
    assert baseline_exit.returncode == 0, (
        f"仓库快照本身应通过，实际 exit={baseline_exit.returncode}：{baseline_exit.stdout}"
    )

    with tempfile.TemporaryDirectory(prefix="b5-8b-inject-") as d:
        tmp = Path(d) / "openapi.json"
        tmp.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(CHECKER), "--spec", str(tmp)],
            capture_output=True,
            text=True,
            cwd=ROOT,
            timeout=120,
        )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 1, f"注入假端点后应判红，实际 exit={proc.returncode}：{out}"
    assert f"POST {fake}" in out, f"判红但没点名注入的端点：{out}"
