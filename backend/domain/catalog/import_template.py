# backend/domain/catalog/import_template.py — Excel 导入模板生成（C8）
"""从 service.py 抽出（2026-12-04：service 触 800 行红线）。

模板与 `import_service.HEADER` 保持同一列序；改动模板必须同步改导入的表头别名与判据。
"""

from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook
from openpyxl.worksheet.datavalidation import DataValidation

from backend.domain.catalog.constants import GRADE_OPTIONS, TOPIC_OPTIONS
from backend.domain.catalog.difficulty import AR_BAND_LABELS, LEXILE_BAND_LABELS

IMPORT_TEMPLATE_HEADERS = [
    "ISBN",
    "书名",
    "作者",
    "AR范围",
    "蓝思值",
    "总词数",
    "主题",
    "适读阶段",
    "副本数",
]


def build_import_template() -> bytes:
    """生成 Excel 导入模板（C8；2026-12-04 改 9 列：AR 范围 + 蓝思值右侧）。

    活动 sheet 仅表头+空行（示例/说明若在活动 sheet 会被当数据导入）；
    示例与说明放第二个 sheet「填写说明」。"""

    wb = Workbook()
    ws = wb.active
    ws.title = "图书导入"
    ws.append(IMPORT_TEMPLATE_HEADERS)
    for _ in range(3):
        ws.append([])
    widths = [18, 32, 18, 12, 16, 10, 14, 24, 9]
    for col, width in zip("ABCDEFGHI", widths, strict=True):
        ws.column_dimensions[col].width = width

    def add_list_dv(column: str, values, title: str) -> None:
        dv = DataValidation(
            type="list",
            formula1=f'"{",".join(values)}"',
            allow_blank=True,
        )
        dv.error = f"请从下拉选项中选择{title}；如需新增取值请先联系管理员"
        dv.errorTitle = "输入错误"
        dv.prompt = f"请选择{title}"
        dv.promptTitle = title
        ws.add_data_validation(dv)
        dv.add(f"{column}2:{column}1048576")

    add_list_dv("D", AR_BAND_LABELS, "AR范围（一般留空，按蓝思自动带入）")
    add_list_dv("E", LEXILE_BAND_LABELS, "蓝思值")
    add_list_dv("G", TOPIC_OPTIONS, "主题")
    add_list_dv("H", GRADE_OPTIONS, "适读阶段")

    guide = wb.create_sheet("填写说明")
    guide.append(["列", "是否必填", "说明"])
    guide.append(
        [
            "ISBN",
            "是（Excel）",
            "重复 ISBN 不重复建书，只加副本；ISBN 必填（单本入库与 Excel 一致，系统不再自动编号）",
        ]
    )
    guide.append(["书名", "必填", "其余列可空，管理端补录"])
    guide.append(["作者", "否", ""])
    guide.append(
        [
            "AR范围",
            "否（920L-1120L 必填）",
            "一般**留空**：系统按蓝思值自动带入 AR。只有蓝思选 920L-1120L 时必须手选 "
            "5.6-6.3 或 6.4-6.9；同时填 AR 与蓝思时两者必须匹配；蓝思也留空时 AR 留空=待配置",
        ]
    )
    guide.append(
        [
            "蓝思值",
            "否",
            "只能填 13 个档位之一（BR70L-10L/…/920L-1120L），BR 表示低于 0L；留空=待配置",
        ]
    )
    guide.append(["总词数", "是", "正整数"])
    guide.append(["主题", "否", "只能填 8 个标准主题之一；填错整行失败"])
    guide.append(["适读阶段", "否", "只能填 6 个年龄档之一；请从下拉选择"])
    guide.append(["副本数", "否", "空=1；范围 1-99"])
    guide.append([])
    guide.append(["示例行（正式导入时请删除或改为真实数据）"])
    guide.append(
        [
            "9780545582889",
            "Brown Bear, Brown Bear, What Do You See?",
            "Bill Martin Jr.",
            "",  # AR 留空：由蓝思 BR70L-10L 自动带入 0-0.9
            "BR70L-10L",
            "120",
            "自然认知",
            "3-4岁（幼儿园）",
            "1",
        ]
    )

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
