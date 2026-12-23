#!/usr/bin/env python
"""管理端响应契约覆盖率（B5-8b，2026-11-30）：`/api/admin/**` 的 200 响应不许是 `unknown`。

为什么需要它：`docs/api/openapi.json` 里管理端曾有 **76 个端点**的 200 响应 schema 是 `{}`
（= `unknown`）——前端 `schema.d.ts` 对它们只能给 `unknown`，`request<T>` 等于没类型；
契约"看起来有"（每端点都在）实则一半没有形状，属于本项目最熟的"假绿"家族。

判据（**两条之一必须成立**）：
  ① 200 响应有**真形状**的 JSON schema：`$ref`（组件模型）或带 `properties` 的内联对象，
     或数组（`items` 非空）、或标量类型；仅有 `{"type": "object"}`（无 properties）不算；
  ② 命中**豁免清单** `BINARY_EXEMPTIONS`（文件下载/二进制流：`FileResponse`/
     `StreamingResponse`/`Response` 或 204 空响应），且每条都写明了理由。

为什么不给二进制端点加 `response_model`（如实声明）：这类端点返回的是**字节流**，
`schema` 只能是 `unknown`/`string(binary)`；强行声明 JSON 模型会让 OpenAPI 撒谎
（"这里返回 JSON"），前端生成器还会把它当对象。故进豁免清单而不是硬塞模型。

只读：本脚本只读 `docs/api/openapi.json`（或 `--spec` 指定的另一份快照），不写任何文件。

用法：
  python scripts/check_admin_response_models.py            # 主流程（exit 0/1）
  python scripts/check_admin_response_models.py --self-test # S1 注入自证
  python scripts/check_admin_response_models.py --spec X.json # 对指定快照判定（用例注入假端点用）
"""

from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

SNAPSHOT = ROOT / "docs" / "api" / "openapi.json"

#: 管理端路径前缀（本检查的全部对象）
ADMIN_PREFIX = "/api/admin"

#: **豁免清单**：返回二进制/文件流（或 204 空响应）的管理端端点 → 理由（必须非空）。
#: 键 = `"METHOD 路径"`（路径与 OpenAPI 快照一致，含 `{path}` 这类占位符）。
BINARY_EXEMPTIONS: dict[str, str] = {
    "GET /api/admin/activities/{activity_id}/cover-media": (
        "活动封面字节流：FileResponse(image/jpeg)，供管理端 <img> 用（query token 双通道）"
    ),
    "GET /api/admin/activity-series/{series_id}/cover-media": (
        "常驻活动封面字节流（批 308）：FileResponse(image/jpeg)，供管理端 <img> 用（query token 双通道）"
    ),
    "GET /api/admin/activities/{activity_id}/detail-image": (
        "活动图文配图字节流：FileResponse（IMAGE_MEDIA_TYPES 按扩展名定 media_type）"
    ),
    "GET /api/admin/audit-logs/export": (
        "审计日志导出：StreamingResponse(xlsx)，Content-Disposition: attachment"
    ),
    "GET /api/admin/books/import-template": (
        "书目导入模板下载：StreamingResponse(xlsx)，附件下载而非 JSON"
    ),
    "GET /api/admin/books/export": (
        "图书列表导出：StreamingResponse(xlsx)，Content-Disposition: attachment"
    ),
    "GET /api/admin/books/{book_id}/audio-media": (
        "书目音频试听：_media_response → FileResponse(audio/mpeg)"
    ),
    "GET /api/admin/books/{book_id}/cover-media": (
        "书目封面：_media_response → FileResponse(image/jpeg)"
    ),
    "GET /api/admin/children/{child_id}/observation-images/{path}": (
        "评估报告图下行：FileResponse(image/jpeg)，按该孩子报告行精确路径校验归属"
    ),
    "GET /api/admin/circle/posts/{post_id}/image": (
        "阅读圈卡片图：FileResponse（image_media_type 按扩展名定 media_type）"
    ),
    "GET /api/admin/circulation/records/export": (
        "借阅记录导出：StreamingResponse(xlsx)，附件下载"
    ),
    "GET /api/admin/dashboard/export": ("仪表盘数据导出：StreamingResponse(xlsx)，附件下载"),
    "GET /api/admin/deposits/ledgers/export": (
        "押金台账导出（批 289）：StreamingResponse(xlsx)，管理台账+监护人可读版双表，附件下载"
    ),
    "GET /api/admin/members/orders/{order_id}/voucher-image": (
        "收款凭证图：FileResponse(image/jpeg)，体内 assert_voucher_viewer 鉴权"
    ),
    "GET /api/admin/notifications/export": ("通知记录导出：StreamingResponse(xlsx)，附件下载"),
    "GET /api/admin/members/children/incomplete/export": (
        "会员资料待补名单导出（批 278）：StreamingResponse(xlsx)，页脚 + child.export_incomplete 审计"
    ),
    "GET /api/admin/orders/export": (
        "订单列表导出（批 274）：StreamingResponse(xlsx)，按当前筛选 + 页脚 + order.export 审计"
    ),
    "GET /api/admin/payments/reconciliations/export.csv": (
        "对账差异全量明细：Response(text/csv)，附件下载"
    ),
    "GET /api/admin/uploads/{path}": (
        "上传文件通用下发：FileResponse（目录白名单，受保护目录另有专用端点）"
    ),
    "GET /api/admin/media/file": (
        "文件管理预览/下载：FileResponse（仅 uploads 内相对路径；query token 与 Bearer 双通道）"
    ),
}

#: 需要检查 200 响应的方法（与 OpenAPI 快照里的操作键同形）
HTTP_METHODS = ("get", "post", "put", "patch", "delete")


def load_spec(path: pathlib.Path) -> dict:
    """读契约快照（唯一输入源）。缺失即红——不允许"没有快照所以跳过"。"""
    if not path.is_file():
        raise SystemExit(f"[FAIL] 契约快照不存在：{path}（先跑 python -m scripts.export_openapi）")
    return json.loads(path.read_text(encoding="utf-8"))


def success_response(op: dict) -> dict:
    """取"成功响应"对象：200 优先，其次 201（创建）。"""
    responses = op.get("responses") or {}
    return responses.get("200") or responses.get("201") or {}


def json_schema_shape(op: dict) -> tuple[bool, str]:
    """判定 200 的 JSON schema 是否**有真形状**。返回 (是否有形状, 说明)。"""
    resp = success_response(op)
    content = resp.get("content") or {}
    if not content:
        # 无 content = 204/无体响应（本仓管理端目前没有这类端点，出现即需显式进豁免清单）
        return False, "无响应体（content 缺失）"
    json_body = content.get("application/json")
    if json_body is None:
        return False, f"无 application/json（实际：{sorted(content)}）"
    schema = json_body.get("schema")
    if not schema:
        return False, "application/json 的 schema 为空"
    if "$ref" in schema:
        return True, "组件模型"
    # 联合类型（`DepositResponse | None` 之类）→ 递归看是否**至少一支**有形状
    for combinator in ("anyOf", "oneOf", "allOf"):
        branches = schema.get(combinator)
        if isinstance(branches, list) and branches:
            if any(_has_shape(b) for b in branches):
                return True, f"{combinator} 联合类型"
            return False, f"{combinator} 各分支均无形状"
    return _has_shape(schema), "内联对象（无 properties = unknown）"


def _has_shape(schema: dict) -> bool:
    """单个 schema 分支是否有形状（`$ref` / 带 properties 的对象 / 非空数组 / 标量）。"""
    if not isinstance(schema, dict):
        return False
    if "$ref" in schema:
        return True
    kind = schema.get("type")
    if kind == "object":
        return bool(schema.get("properties"))
    if kind == "array":
        return bool(schema.get("items"))
    return bool(kind)


def iter_admin_ops(spec: dict) -> list[tuple[str, str, dict]]:
    """枚举 `/api/admin/**` 的操作：[(METHOD 大写, 路径, 操作对象)]，按路径+方法排序。"""
    out: list[tuple[str, str, dict]] = []
    for path, ops in (spec.get("paths") or {}).items():
        if not path.startswith(ADMIN_PREFIX):
            continue
        for method in HTTP_METHODS:
            op = ops.get(method)
            if isinstance(op, dict):
                out.append((method.upper(), path, op))
    return sorted(out, key=lambda t: (t[1], t[0]))


def find_violations(spec: dict, exemptions: dict[str, str] | None = None) -> list[str]:
    """判定（**唯一实现**：main 与用例共用，避免同一口径两份代码）。

    返回违例清单（空 = 通过）。每条形如 `GET /api/admin/x: 原因`。
    """
    exemptions = BINARY_EXEMPTIONS if exemptions is None else exemptions
    violations: list[str] = []
    for method, path, op in iter_admin_ops(spec):
        key = f"{method} {path}"
        has_shape, why = json_schema_shape(op)
        if has_shape:
            continue
        if key in exemptions:
            if not exemptions[key].strip():
                violations.append(f"{key}: 在豁免清单里但**没有写理由**（二进制端点必须逐条说明）")
            continue
        violations.append(f"{key}: 200 响应仍是 unknown（{why}）——补 response_model 或进豁免清单")
    return violations


def stale_exemptions(spec: dict, exemptions: dict[str, str] | None = None) -> list[str]:
    """豁免清单里"已经不存在"或"其实已有形状"的条目（防止清单变成垃圾桶）。"""
    exemptions = BINARY_EXEMPTIONS if exemptions is None else exemptions
    present = {f"{m} {p}": op for m, p, op in iter_admin_ops(spec)}
    stale: list[str] = []
    for key in sorted(exemptions):
        op = present.get(key)
        if op is None:
            stale.append(f"{key}: 契约里没有这个操作（豁免清单过期）")
            continue
        if json_schema_shape(op)[0]:
            stale.append(f"{key}: 已经有真形状 schema，不该再豁免")
    return stale


#: 自证夹具用的最小契约（结构与真实快照同形：paths → 方法 → responses.200.content）
_FIXTURE_OK = {
    "paths": {
        "/api/admin/good": {
            "get": {
                "responses": {
                    "200": {
                        "content": {
                            "application/json": {"schema": {"$ref": "#/components/schemas/Ok"}}
                        }
                    }
                }
            }
        },
        "/api/admin/file": {
            "get": {"responses": {"200": {"content": {"application/json": {"schema": {}}}}}}
        },
    },
    "components": {
        "schemas": {"Ok": {"type": "object", "properties": {"id": {"type": "integer"}}}}
    },
}

_FIXTURE_EXEMPT = {"GET /api/admin/file": "自证夹具：模拟二进制下载（FileResponse）"}


def self_test() -> int:
    """S1 注入自证：unknown 必须判红、豁免必须有理由、过期豁免必须判红、合规样本零误报。"""
    bad = 0

    # ① 合规样本（一个 $ref + 一个带理由的豁免）→ 零违例
    if find_violations(_FIXTURE_OK, _FIXTURE_EXEMPT):
        print(f"✗ S1 合规样本误报: {find_violations(_FIXTURE_OK, _FIXTURE_EXEMPT)}")
        bad += 1

    # ② 把豁免拿掉 → 那个 `{}` 端点必须被判红（"塞进豁免清单"以外无路可走）
    got = find_violations(_FIXTURE_OK, {})
    if not any("GET /api/admin/file" in v and "unknown" in v for v in got):
        print(f"✗ S1 「unknown 响应未判红」未命中: {got}")
        bad += 1

    # ③ 假端点：注入一条全新的 `{}` 端点 → 必须判红（用例用它模拟"新端点忘了补模型"）
    injected = json.loads(json.dumps(_FIXTURE_OK))
    injected["paths"]["/api/admin/injected"] = {
        "post": {"responses": {"200": {"content": {"application/json": {"schema": {}}}}}}
    }
    got = find_violations(injected, _FIXTURE_EXEMPT)
    if not any("POST /api/admin/injected" in v for v in got):
        print(f"✗ S1 「新端点未补模型」未命中: {got}")
        bad += 1

    # ④ 豁免条目没写理由 → 必须判红（豁免不是免检通道）
    got = find_violations(_FIXTURE_OK, {"GET /api/admin/file": "  "})
    if not any("没有写理由" in v for v in got):
        print(f"✗ S1 「豁免无理由」未命中: {got}")
        bad += 1

    # ⑤ 豁免了一个其实已有形状的端点 → 必须判红（清单过期/滥用）
    got = stale_exemptions(_FIXTURE_OK, {"GET /api/admin/good": "不该豁免"})
    if not any("already" in v or "不该再豁免" in v for v in got):
        print(f"✗ S1 「豁免已成形端点」未命中: {got}")
        bad += 1

    # ⑥ 豁免了契约里不存在的端点 → 必须判红（清单随端点删除而腐化）
    got = stale_exemptions(_FIXTURE_OK, {"GET /api/admin/ghost": "已删端点"})
    if not any("ghost" in v and "没有这个操作" in v for v in got):
        print(f"✗ S1 「豁免不存在端点」未命中: {got}")
        bad += 1

    if bad:
        print(f"✗ S1 注入自检失败 {bad} 项")
        return 1
    print(
        "✓ S1 注入自检通过（unknown 判红 / 假端点注入 / 豁免无理由 / 过期豁免 / 删端点六类全命中）"
    )
    return 0


def _spec_arg(argv: list[str]) -> pathlib.Path:
    if "--spec" in argv:
        idx = argv.index("--spec")
        if idx + 1 >= len(argv):
            raise SystemExit("--spec 需要一个路径参数")
        return pathlib.Path(argv[idx + 1])
    return SNAPSHOT


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    spec = load_spec(_spec_arg(argv))
    ops = iter_admin_ops(spec)
    violations = find_violations(spec)
    stale = stale_exemptions(spec)
    if violations or stale:
        print(f"[admin-response-models] ✗ 管理端响应契约不达标（{len(violations)} 处缺模型）：")
        for v in violations:
            print(f"  ✗ {v}")
        for s in stale:
            print(f"  ✗ {s}")
        return 1
    covered = len(ops) - len(BINARY_EXEMPTIONS)
    print(
        f"[admin-response-models] ✓ 管理端 {len(ops)} 个操作：{covered} 个有真形状响应模型，"
        f"{len(BINARY_EXEMPTIONS)} 个二进制/文件流豁免（逐条已注明理由）"
    )
    return 0


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        raise SystemExit(self_test())
    raise SystemExit(main())
