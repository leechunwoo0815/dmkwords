# backend/domain/catalog/constants.py — catalog 域常量（前后端人工同步）

import re

# 主题白名单（2026-12-04 甲方裁决：沿用小程序书城 8 个固定主题并强校验）。
# 此前这 8 个值只写在小程序 `pages/books/books.js`，后端不校验 → 客户填「科普」也能入库，
# 3000 本录完后按主题筛选会漏书。现在收进后端作为唯一事实源，导入/编辑共用。
TOPIC_OPTIONS = [
    "韵文启蒙",
    "自然认知",
    "想象力",
    "幽默桥梁书",
    "奇幻章节书",
    "科普百科",
    "成长故事",
    "侦探冒险",
]

# 适读阶段下拉选项（与 admin-web/src/constants/grade.ts 保持一致）
GRADE_OPTIONS = [
    "3-4岁（幼儿园）",
    "5-6岁（幼儿园大班）",
    "7-8岁（小学低年级）",
    "9-10岁（小学中年级）",
    "11-12岁（小学高年级）",
    "13-15岁（初中）",
]

# ISBN 校验（10 位含校验位 X / 13 位）
ISBN_RE = re.compile(r"^\d{9}[\dXx]$|^\d{13}$")

# ISBN 清洗（create / update / Excel 导入三路共用，第一百九十七批统一到这里）。
#
# 2026-11-30 甲方反馈：Excel 里客户可能写成 `'2000000000022`（Excel 文本标记 / 手输前缀）、
# `ISBN 978-0-545-58288-9 (pbk)`、全角数字等——要求后台统一"只保留有效 ISBN 字符"。
#
# 口径（只删不加）：**全角→半角（NFKC）后只保留 0-9 与 X**。我们从不补数字，
# 所以不会把垃圾"洗成"一个看起来有效的号；删完长度不对仍判非法（10 位含校验位 X / 13 位）。
# 注意：不做校验位计算——测试与存量数据里存在"长度合法但校验位不对"的号，
# 加校验会把它们变成硬错误（历史口径，改口径需单独评估）。
_ISBN_KEEP_RE = re.compile(r"[^0-9Xx]")


def clean_isbn(value: str | None) -> str:
    """把"人写的 ISBN"洗成纯 ISBN 字符：全角转半角、去掉所有非 0-9/X 的字符。"""
    import unicodedata

    text = unicodedata.normalize("NFKC", value or "")
    return _ISBN_KEEP_RE.sub("", text)
