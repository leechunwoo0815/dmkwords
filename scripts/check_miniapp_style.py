"""小程序风格基准机械门禁（2026-09-13，任务包-20260913 §五 落地）。

十四条规则（R1–R7 = 最初七条；R8–R11 = 后续插修补入；R12/R13 = 2026-09-16，R14 = 2026-09-20）：
  R1 裸色值:    pages/components/custom-tab-bar 的 wxss 禁止色值字面量（app.wxss 定义令牌除外）
  R2 内联样式:  wxml 禁止 style= 写死颜色/尺寸（{{}} 动态绑定除外）；布局原语 WARN
  R3 同义类:    页面 wxss 禁止重复定义公共类（.empty-text/.section-title/...）
  R4 孤儿文件:  pages/ 下未被 app.json 注册且未被 @import 引用的样式/页面文件 = 0
  R5 JSON 值域: app.json 与页面 json 中的 hex 必须精确等于令牌值；页面 json 禁设
                navigationBarBackgroundColor
  R6 规范名:    禁 var(--text-tertiary)（用 --muted）；var(--primary) WARN（用 --accent）
  R7 禁项:      oklch(/backdrop-filter 任意 wxss=0；!important 出 app.wxss=0
  R8 样式语法:   wxss 语法（选择器/声明）解析失败 = 0
  R9 花括号结构: wxss 花括号配对失衡 = 0
  R10 组件变量兜底: 拿不到 page 变量的组件，var(--x) 必须带字面兜底
  R11 非法选择器: 选择器位置出现 var()（会让整个分包 WXSS 编译失败）
  R12 悬空类名:  WXML 用到的类名必须在**本页作用域**（同目录 wxss + app.wxss + @import 链）有定义；
                 别的页面定义了同名类不算（WXSS 按页隔离）。专治「设计做完、模板没接」——
                 WXML 写 `speed-chip-active`、WXSS 定义 `.speed-chip.active` → 选中态永远不亮。
                 已知存量走 R12_BASELINE（只许减不许增），新增直接 FAIL。
  R13 图标槽位:  R13a = 图标槽位（class 含 icon/emoji）里禁止平台 emoji（三端渲染不一致、
                 颜色与令牌无关）；R13b = 引用的图标资产必须真实存在（`/icons/ui/*.png` 与
                 `icon-name`）。排版字形（✓ ✕ ★ ☆ ▶ 等 TYPO_GLYPHS）是设计系统文字符号，
                 在白名单内、不算 emoji（R13a 误报源，已实证）。
  R15 WXML 表达式: `{{ }}` 里**禁止方法调用**（WXML 不是 JS：indexOf/split/map 之类在模板
                 表达式里不可用 → 静默得 undefined → 条件恒真/恒假）。2026-09-21 实锤：
                 护照里程碑 `{{passport.milestones_awarded.indexOf(item) !== -1 ? ...}}` 恒真，
                 六枚里程碑全部显示"已达成"（真机 computedStyle 六格全 rgba(.92) 实线）。
  R14 WXML 结构: wxml **注释必须以 `-->` 收尾**、标签必须正确闭合（跨行标签也算）。
                 专治「注释写成 `*/`（JS 习惯）→ 注释吞掉半页模板 → 标签配对错位」：
                 2026-09-20 实测该错误让小程序整页编译失败，且**报错行指向的是别处**
                 （`.wxml:79: expect end-tag view, near block`），模拟器停在旧帧极难定位。
  R16 类名两端对账（2026-09-23，G2 定标；规则见 docs/15 §15.8）:
                 **R16a 死类名** = 本页 wxss 定义了、但本页 wxml（含插值可判部分）+ js 文本里都找不到
                 → 死样式或"名字对不上"；基线按**文件计数**（首扫 725 条 / 26 文件，只减不增）。
                 **R16b JS 提供的类名必须存在** = JS 里以类名身份给出的字符串（`cls:`/`className:`/
                 `class:` 的值）必须在本页 wxss 作用域内有定义 → 否则端上**静默不生效**。
                 专治 R12 的反方向盲区：订单图标 JS 给 `type1`、WXSS 写 `.order-icon-type1`
                 → 底色从上线起从未生效、且无任何报错（错误库 §一百）。
  R17 注释完整性: wxss **注释不可嵌套**——注释体里再出现注释开头符，内层终结符会让本注释
                 提前结束，残文被当成 CSS 规则（R8 查属性名、R9 查花括号配平，都看不见这种
                 「看起来闭合了、残文里又没有花括号」的形态）。同时禁止注释/字符串外出现反引号
                 （不是合法 WXSS 记号，编译器报 unexpected 并让**整个分包**渲染失败）。
                 2026-10-25 实锤：B2 批给 profile-card.wxss 写说明注释时嵌了一句完整注释，
                 member-pkg 分包 8 页全白屏，而当时门禁全绿。
  R18 元素通配子选择器: `父类 > view/image/text/...`（末端是**裸元素名**）禁止设置 `position` /
                 `z-index`。这类选择器特异性 0,1,1，会静默压过组件自己的类规则（0,1,0）：
                 2026-12-02 审核版实锤——`.reader-page > view { position: relative; z-index: 1 }`
                 把 `.reader-bg-mask { position: fixed }` 改写成 relative，遮罩以 100vw×100vh
                 占据文档流首屏 → 播放页白屏（正文被推到屏外）。定位一律用类名点名。
  ↑ R1–R7 为最初七条；R8–R11 为后续插修补入；R12/R13 为 2026-09-16 两批补入；R14 为 2026-09-20 补入；
    R16 为 2026-09-23 补入（G2 定标：先立 docs/15 §15.8 规范，再设门禁）；R17 为 2026-10-25 补入
    （第十轮 B2 补丁：分包整包白屏而门禁全绿的形态）；R18 为 2026-12-02 补入
    （播放页白屏：通配子选择器改写了 fixed 背景层的定位）。
    **以 main() 实际打印的规则清单为准**（历史教训：docstring 只列七条、实现已十一条，
    2026-09-20 又发现漏列 R13——文档与代码不同步是这类检查器的惯犯，改规则必改本清单）。

三重自证（防"检查器自身假绿"）：
  S1 注入自检:  对内置违例样本运行全部检测器，必须全部命中
  S2 空结果自检: 扫描到 0 个 wxss / 0 个注册页 = FAIL（A-1 盲区形状）
  S3 基线数字:  打印 页面/wxss/色值 计数，低于常识下限 = FAIL

豁免白名单：集中在下方 WHITELIST（文件+行内容正则+理由+日期），初始 0 条；
非空时输出中打印全清单。页面 wxss 顶部注释不构成豁免。

⚠ 本检查器不能替代目视：遮挡/覆盖/错位仍需截图证据。
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MINIAPP = REPO / "miniapp"

# 豁免白名单: (文件路径后缀, 行内容正则, 理由, 日期)。初始 0 条，遇一例议一例。
WHITELIST: list[tuple[str, str, str, str]] = [
    # 品牌多色渐变/专属 tint：令牌体系无法表达多色渐变与品牌专属色，
    #   按《专家答复书》裁定 5.1「确需裸值（渐变遮罩/品牌金）必须登记」逐条登记。
    (
        "pages/circle/circle.wxss",
        r"#fff2e6|#ffe8f0",
        "赞通知条 桃→粉品牌渐变（HEAD 原值，令牌表达不了）",
        "2026-09-14",
    ),
    (
        "pages/circle/circle.wxss",
        r"#fff8de|#ffe9a8|#f7c552",
        "播报条 三段金渐变（HEAD 原值）",
        "2026-09-14",
    ),
    (
        "pages/circle/profile.wxss",
        r"#fff1c9|#ffe0e8",
        "名片页 奶油→粉渐变（HEAD 原值）",
        "2026-09-14",
    ),
    (
        "pages/reading-pkg/book-detail/book-detail.wxss",
        r"#fdecec|#f5c2c2",
        "逾期警示 淡红实底/描边（HEAD 原值，--error-soft 会冲淡）",
        "2026-09-14",
    ),
    (
        "components/loading-skeleton/loading-skeleton.wxss",
        r"#f4efe2",
        "骨架屏 shimmer 高光带（HEAD 原值）",
        "2026-09-14",
    ),
    (
        "pages/activity-pkg/activity-detail/activity-detail.wxss",
        r"rgba\(38, 36, 25, 0\.04\)",
        "信息卡硬阴影（HEAD 原值，无对应令牌）",
        "2026-09-14",
    ),
    (
        "pages/login/login.wxss",
        r"#07C160",
        "微信品牌绿：微信登录按钮品牌色（页面源码已注释登记 intentional）",
        "2026-09-13",
    ),
]

# 常识下限（S3）：低于即视为扫描范围损坏
MIN_PAGES = 25
MIN_WXSS = 30

COLOR_PROPS = {
    "color",
    "background",
    "background-color",
    "border-color",
    "border-top-color",
    "border-right-color",
    "border-bottom-color",
    "border-left-color",
    "box-shadow",
    "text-shadow",
    "outline-color",
    "fill",
    "stroke",
    "caret-color",
    "text-decoration-color",
}
SIZE_PROPS = {
    "font-size",
    "width",
    "height",
    "min-width",
    "max-width",
    "min-height",
    "max-height",
    "margin",
    "margin-top",
    "margin-right",
    "margin-bottom",
    "margin-left",
    "padding",
    "padding-top",
    "padding-right",
    "padding-bottom",
    "padding-left",
    "top",
    "bottom",
    "left",
    "right",
    "border-radius",
    "border-width",
    "line-height",
    "gap",
    "row-gap",
    "column-gap",
    "flex-basis",
    "letter-spacing",
}
LAYOUT_PROPS = {
    "display",
    "flex",
    "flex-direction",
    "justify-content",
    "align-items",
    "align-content",
    "align-self",
    "flex-wrap",
    "position",
    "text-align",
    "overflow",
    "overflow-x",
    "overflow-y",
    "white-space",
    "z-index",
    "transform",
    "vertical-align",
    "object-fit",
    "float",
    "clear",
}
SYNONYM_CLASSES = [
    "empty-text",
    "section-title",
    "list-item",
    "submit-btn",
    "info-row",
    "info-label",
    "info-value",
]
NAMED_COLORS = (
    "white|black|silver|gray|grey|red|maroon|yellow|olive|lime|green|aqua|"
    "cyan|teal|blue|navy|fuchsia|magenta|purple|orange|gold|pink|snow|brown|"
    "ivory|beige|wheat|tan|coral|salmon|khaki|plum|violet|indigo|orchid"
)
RE_HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
RE_FUNC_COLOR = re.compile(r"\b(rgba?|hsla?|oklch|oklab)\([^)]*\)")
RE_NAMED = re.compile(rf"(?<![\w-])({NAMED_COLORS})(?![\w-])")
RE_COMMENT = re.compile(r"/\*.*?\*/", re.S)


def strip_comments(text: str) -> str:
    """去注释但保留换行数——报告行号与源文件一致。"""
    return RE_COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), text)


RE_STYLE_ATTR = re.compile(r"""\bstyle\s*=\s*"([^"]*)\"""")
RE_DECL = re.compile(r"([a-zA-Z-]+)\s*:\s*([^;]+)")
RE_SYNDEF = re.compile(r"\.(" + "|".join(SYNONYM_CLASSES) + r")\s*[,{]")
RE_TEXT_TERTIARY = re.compile(r"var\(--text-tertiary\)")
RE_PRIMARY = re.compile(r"var\(--primary\)")
RE_FORBIDDEN = re.compile(r"\boklch\(|backdrop-filter\s*:")
RE_IMPORTANT = re.compile(r"!important")
RE_IMPORT = re.compile(r"@import\s+[\"']?([^\"';]+)")
RE_PROP_VAR = re.compile(r"^\s*var\(--", re.M)  # 属性名位置出现 var(
RE_VAR_NESTED = re.compile(r"var\(--var\(")  # var 二次包裹
RE_VAR_PROP_SUFFIX = re.compile(r"var\(--[a-z0-9-]+\)-[a-z]")  # var() 后跟 -属性片段


def norm_hex(value: str) -> str | None:
    v = value.strip().lower()
    if not v.startswith("#"):
        return None
    body = v[1:]
    if len(body) in (3, 4):
        body = "".join(c * 2 for c in body)
    if len(body) not in (6, 8) or not re.fullmatch(r"[0-9a-f]+", body):
        return None
    return "#" + body


def norm_rgba(value: str) -> str | None:
    v = re.sub(r"\s+", "", value)
    m = re.fullmatch(r"(rgba?)\(([^)]+)\)", v)
    if not m:
        return None
    parts = [p.strip() for p in m.group(2).split(",")]
    if len(parts) not in (3, 4):
        return None
    try:
        nums = [round(float(p)) for p in parts[:3]]
        alpha = round(float(parts[3]), 2) if len(parts) == 4 else 1.0
    except ValueError:
        return None
    return f"{m.group(1)}({','.join(str(n) for n in nums)},{alpha:g})"


def token_values(app_wxss_text: str) -> set[str]:
    """app.wxss page{} 内定义的全部令牌值（hex/rgba 归一化）。"""
    vals: set[str] = set()
    for line in app_wxss_text.splitlines():
        line = strip_comments(line)
        m = re.match(r"\s*--[a-zA-Z0-9-]+\s*:\s*([^;]+);", line)
        if not m:
            continue
        v = m.group(1).strip()
        h = norm_hex(v)
        if h:
            vals.add(h)
        r = norm_rgba(v)
        if r:
            vals.add(r)
    return vals


def load_tokens() -> tuple[set[str], dict[str, str]]:
    text = MINIAPP.joinpath("app.wxss").read_text(encoding="utf-8")
    names: dict[str, str] = {}
    for line in text.splitlines():
        line = strip_comments(line)
        m = re.match(r"\s*(--[a-zA-Z0-9-]+)\s*:\s*([^;]+);", line)
        if m:
            names[m.group(1)] = m.group(1).strip()
    return token_values(text), names


def registered_pages() -> list[str]:
    cfg = json.loads(MINIAPP.joinpath("app.json").read_text(encoding="utf-8"))
    pages = list(cfg.get("pages", []))
    for pkg in cfg.get("subPackages", []):
        root = pkg.get("root", "").rstrip("/")
        for p in pkg.get("pages", []):
            pages.append(f"{root}/{p}")
    return pages


def wxss_files() -> list[Path]:
    files = [MINIAPP / "app.wxss"]
    files += sorted((MINIAPP / "pages").rglob("*.wxss"))
    files += sorted((MINIAPP / "components").rglob("*.wxss"))
    files += sorted((MINIAPP / "custom-tab-bar").rglob("*.wxss"))
    return [f for f in files if f.is_file()]


def exempted(rel: str, line: str) -> bool:
    for suffix, pattern, _reason, _date in WHITELIST:
        if rel.endswith(suffix) and re.search(pattern, line):
            return True
    return False


def in_var_fallback(line: str, pos: int) -> bool:
    """pos 处字面量是否落在 var(--x, <字面>) 兜底位。
    E-20260914 教训：custom-tab-bar 等组件拿不到 page 变量，
    必须写 var(--x, #hex) 兜底——这种字面量是正确写法，不算裸色违规。"""
    depth = 0
    for j in range(pos - 1, -1, -1):
        c = line[j]
        if c == ")":
            depth += 1
        elif c == "(":
            if depth == 0:
                if line[max(0, j - 3) : j] == "var":
                    return "," in line[j:pos]
                return False
            depth -= 1
    return False


def scan_colors(app_wxss: Path, wxss: list[Path], tokens: set[str], base: Path = MINIAPP):
    """R1: 返回 [(file, line_no, raw, kind)]，kind∈{'token-equal','true-split','func','named'}。"""
    out: list[tuple[str, int, str, str]] = []
    for f in wxss:
        if f.resolve() == app_wxss.resolve():
            continue
        rel = str(f.relative_to(base))
        text = strip_comments(f.read_text(encoding="utf-8"))
        for i, line in enumerate(text.splitlines(), 1):
            if exempted(rel, line):
                continue
            for m in RE_HEX.finditer(line):
                h = norm_hex(m.group(0))
                if h is None:
                    continue
                if in_var_fallback(line, m.start()):
                    continue  # var(--x, #hex) 字面兜底：组件场景正确写法
                kind = "token-equal" if h in tokens else "true-split"
                out.append((rel, i, m.group(0), kind))
            for m in RE_FUNC_COLOR.finditer(line):
                if "var(" in m.group(0):
                    continue  # rgba(var(--x-rgb), a) 属令牌引用，不算裸值
                if in_var_fallback(line, m.start()):
                    continue  # var(--x, rgba(...)) 字面兜底
                kind = "func"
                r = norm_rgba(m.group(0))
                if r and r in tokens:
                    kind = "token-equal"
                out.append((rel, i, m.group(0), kind))
            # 只扫声明区（{ 之后）：.sc-icon.blue 这类类名不算具名色
            decl_part = line.split("{")[-1]
            for m in RE_NAMED.finditer(decl_part):
                out.append((rel, i, m.group(0), "named"))
    return out


def scan_inline_style(pages: list[str], base: Path = MINIAPP):
    """R2: (hard[(f,l,decl)], warn[(f,l,decl)])。仅扫已注册页面 wxml。"""
    hard, warn = [], []
    for page in pages:
        f = base / (page + ".wxml")
        if not f.is_file():
            continue
        rel = str(f.relative_to(base))
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            for sm in RE_STYLE_ATTR.finditer(line):
                val = sm.group(1)
                if "{{" in val:
                    continue
                if exempted(rel, line):
                    continue
                for dm in RE_DECL.finditer(val):
                    prop, pv = dm.group(1).strip(), dm.group(2).strip()
                    entry = (rel, i, f"{prop}:{pv}")
                    if (
                        prop in COLOR_PROPS
                        or RE_HEX.search(pv)
                        or RE_FUNC_COLOR.search(pv)
                        or RE_NAMED.search(pv)
                    ):
                        hard.append(entry)
                    elif prop in SIZE_PROPS:
                        hard.append(entry)
                    elif prop in LAYOUT_PROPS:
                        warn.append(entry)
    return hard, warn


def scan_synonyms(wxss: list[Path], base: Path = MINIAPP):
    """R3: 页面 wxss 中重复定义公共类。"""
    out = []
    for f in wxss:
        rel = str(f.relative_to(base))
        if rel == "app.wxss" or rel.startswith("components/"):
            continue
        text = strip_comments(f.read_text(encoding="utf-8"))
        for i, line in enumerate(text.splitlines(), 1):
            for m in RE_SYNDEF.finditer(line):
                if not exempted(rel, line):
                    out.append((rel, i, m.group(0)))
    return out


def scan_orphans(pages: list[str], base: Path = MINIAPP):
    """R4: pages/ 下未注册且未被 @import 引用的文件。"""
    registered = set(pages)
    imported: set[str] = set()
    for f in base.rglob("*.wxss"):
        for m in RE_IMPORT.finditer(f.read_text(encoding="utf-8")):
            target = m.group(1).strip()
            if target.endswith(".wxss"):
                tgt = (f.parent / target).resolve()
                if tgt.is_file() and base in tgt.parents:
                    imported.add(str(tgt.relative_to(base)))
    # wxml 的 <include src> / <import src> 引用同样算"被引用"
    for f in base.rglob("*.wxml"):
        for m in re.finditer(
            r"<(?:include|import)\s+src=\"([^\"]+)\"", f.read_text(encoding="utf-8")
        ):
            tgt = (f.parent / m.group(1)).resolve()
            if tgt.is_file() and base in tgt.parents:
                imported.add(str(tgt.relative_to(base)))
    out = []
    pages_dir = base / "pages"
    for f in sorted(pages_dir.rglob("*")):
        if f.suffix not in (".wxss", ".wxml", ".js", ".json") or not f.is_file():
            continue
        rel = str(f.relative_to(base))
        stem = f.with_suffix("").relative_to(base).as_posix()
        if stem in registered or rel in imported:
            continue
        out.append(rel)
    return out


def scan_json(pages: list[str], tokens: set[str], base: Path = MINIAPP):
    """R5: JSON 层值域校验 + 页面 json 禁设 navigationBarBackgroundColor。"""
    out = []
    json_files = [base / "app.json"]
    json_files += [base / (p + ".json") for p in pages]
    for f in json_files:
        if not f.is_file():
            continue
        rel = str(f.relative_to(base))
        cfg = json.loads(f.read_text(encoding="utf-8"))

        def walk(node: object, key: str | None = None, rel: str = rel) -> None:
            if isinstance(node, dict):
                for k, v in node.items():
                    walk(v, k)
            elif isinstance(node, list):
                for v in node:
                    walk(v, key)
            elif isinstance(node, str):
                if key == "navigationBarBackgroundColor" and rel != "app.json":
                    out.append((rel, 0, "navigationBarBackgroundColor 禁设（保持继承）"))
                    return
                for hm in RE_HEX.finditer(node):
                    h = norm_hex(hm.group(0))
                    if h and h not in tokens:
                        out.append((rel, 0, f"hex {hm.group(0)} 不在令牌值集合"))

        walk(cfg)
    return out


def scan_canonical(wxss: list[Path], base: Path = MINIAPP):
    """R6: canonical 令牌名（--text-tertiary 禁用；--primary WARN）。"""
    hard, warn = [], []
    for f in wxss:
        rel = str(f.relative_to(base))
        for i, line in enumerate(strip_comments(f.read_text(encoding="utf-8")).splitlines(), 1):
            if RE_TEXT_TERTIARY.search(line):
                hard.append((rel, i, "var(--text-tertiary) → 用 var(--muted)"))
            elif RE_PRIMARY.search(line) and rel != "app.wxss":
                warn.append((rel, i, "var(--primary) → 新代码用 var(--accent)"))
    return hard, warn


def scan_forbidden(wxss: list[Path], app_wxss: Path, base: Path = MINIAPP):
    """R7: oklch(/backdrop-filter 全禁；!important 出 app.wxss 即违规。"""
    out = []
    for f in wxss:
        is_app = f.resolve() == app_wxss.resolve()
        rel = str(f.relative_to(base))
        for i, line in enumerate(strip_comments(f.read_text(encoding="utf-8")).splitlines(), 1):
            if RE_FORBIDDEN.search(line):
                out.append((rel, i, m_group(line)))
            if not is_app and RE_IMPORTANT.search(line):
                out.append((rel, i, "!important"))
    return out


def scan_element_child_position(wxss: list[Path], base: Path = MINIAPP):
    """R18: `父类 > 裸元素名` 组合选择器禁止设置 position / z-index。

    为什么单列一条：这类选择器的特异性是 0,1,1（一个类 + 一个元素），**高于**任何
    `.某个背景层类`（0,1,0）——只要父容器里有**任何** `view` 子节点，它就会被这条规则
    顺手改掉定位。2026-12-02 审核版事故正是如此：毛玻璃背景层 `.reader-bg-mask` 的
    `position: fixed` 被 `.reader-page > view` 覆盖成 `relative`，100vh 遮罩落回文档流
    占满首屏，正文被推到屏外 → 家长点「开始听」只看到白屏（视觉上"整页没内容"）。
    定位/层级一律用类名点名（`.reader-page .player-section`），不要用元素通配子选择器。
    """
    out: list[tuple[str, int, str]] = []
    for f in wxss:
        rel = str(f.relative_to(base))
        text = RE_WXSS_COMMENT.sub(" ", f.read_text(encoding="utf-8"))
        text = re.sub(r"@import[^;]*;", " ", text)
        for m in re.finditer(r"([^{};]*)\{([^{}]*)\}", text):
            selector, body = m.group(1).strip(), m.group(2)
            if not re.search(r"(?:^|;)\s*(?:position|z-index)\s*:", body):
                continue
            for part in selector.split(","):
                part = part.strip()
                if ">" not in part:
                    continue
                last = part.rsplit(">", 1)[1].strip()
                if re.fullmatch(r"[A-Za-z][\w-]*", last):
                    line = text.count("\n", 0, m.start()) + 1
                    out.append((rel, line, part))
    return out


def scan_syntax(wxss: list[Path], base: Path = MINIAPP):
    """R8: 属性名/嵌套 var 损坏检测（字符串替换手术的后遗症）。"""
    out = []
    for f in wxss:
        rel = str(f.relative_to(base))
        text = f.read_text(encoding="utf-8")
        if RE_VAR_NESTED.search(text):
            out.append((rel, 0, "var 二次包裹 var(--var("))
        if RE_PROP_VAR.search(text):
            out.append((rel, 0, "属性名位置出现 var(--"))
        for m in RE_VAR_PROP_SUFFIX.finditer(text):
            out.append((rel, 0, f"var() 后跟属性片段: {m.group(0)}"))
    return out


FALLBACK_REQUIRED = ("custom-tab-bar/index.wxss", "components/avatar-ring/avatar-ring.wxss")


def scan_brace_structure(wxss: list[Path], base: Path = MINIAPP):
    """R9: 花括号嵌套结构校验。

    E-20260914 事故教训：count('{')==count('}') 只保证数量相等，
    「缺中间 + 补尾括号」会让数量平衡而结构非法 → 样式编译失败 → 渲染层全灭。
    """
    out = []
    for f in wxss:
        rel = str(f.relative_to(base))
        text = f.read_text(encoding="utf-8")
        depth, line, i, n = 0, 1, 0, len(text)
        while i < n:
            c = text[i]
            if c == "\n":
                line += 1
            elif c == "/" and i + 1 < n and text[i + 1] == "*":
                j = text.find("*/", i + 2)
                if j == -1:
                    out.append((rel, line, "注释未闭合"))
                    break
                line += text.count("\n", i, j)
                i = j + 2
                continue
            elif c in "\"'":
                q = c
                j = i + 1
                while j < n and text[j] != q:
                    if text[j] == "\\":
                        j += 2
                        continue
                    j += 1
                line += text.count("\n", i, j)
                i = j + 1
                continue
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth < 0:
                    out.append((rel, line, "多余 '}'（嵌套深度变负）"))
                    depth = 0
            i += 1
        else:
            if depth != 0:
                out.append((rel, 0, f"未闭合 '{{' × {depth}"))
    return out


def _wxss_comment_spans(text: str) -> list[tuple[int, int, str, bool]]:
    """R17 辅助：按 CSS 词法扫注释区间（字符串里的注释开头符不算）。

    返回 `[(注释起始行号, 注释起始下标, 注释体, 是否未闭合), ...]`。
    """
    spans: list[tuple[int, int, str, bool]] = []
    i, n, line = 0, len(text), 1
    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            end = n if j < 0 else j
            spans.append((line, i, text[i + 2 : end], j < 0))
            if j < 0:
                line += text.count("\n", i, n)
                i = n
            else:
                line += text.count("\n", i, j + 2)
                i = j + 2
            continue
        if c in "\"'":
            q = c
            j = i + 1
            while j < n and text[j] != q:
                if text[j] == "\\":
                    j += 2
                    continue
                j += 1
            line += text.count("\n", i, j)
            i = j + 1
            continue
        i += 1
    return spans


def _mask_wxss_comments_and_strings(text: str) -> str:
    """长度保持地把注释与字符串**内容**换成空格（行号因此不错位）。

    用途：判定"注释外/字符串外有没有某个记号"。字符串在 CSS 里可以合法包含反引号
    （`content: "`"` 这类），所以只挖掉内容、留下的引号本身不参与记号扫描。
    """
    out = list(text)
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            end = n if j < 0 else j + 2
            for k in range(i, end):
                if out[k] != "\n":
                    out[k] = " "
            i = end
            continue
        if c in "\"'":
            q = c
            j = i + 1
            while j < n and text[j] != q:
                if text[j] == "\\":
                    j += 2
                    continue
                j += 1
            for k in range(i + 1, min(j, n)):
                if out[k] != "\n":
                    out[k] = " "
            i = j + 1
            continue
        i += 1
    return "".join(out)


def scan_wxss_comment_integrity(wxss: list[Path], base: Path = MINIAPP):
    """R17: wxss 注释不可嵌套 + 注释/字符串外禁反引号（第十轮 B2 补丁，2026-10-25）。

    E-20261025 事故（真发生、且当时门禁全绿）：B2 批给 `profile-card.wxss` 写说明注释时，
    正文里嵌了一句完整的「注释里再写注释」。**CSS/WXSS 注释不可嵌套**——内层的注释终结符
    让外层注释提前结束，剩下的残文（里面有反引号）被当成 CSS 规则，微信编译器直接报
    `unexpected ...` → **member-pkg 整个分包 8 个页面全部白屏**。
    原先看不见的原因：R8 查属性名损坏、R9 查花括号配平与"注释未闭合"，而这里注释
    **看起来是闭合的**、残文里连一个花括号都没有（`.m { ... }` 自己配平）→ 两条判据都判绿。
    判据只认"结构性事实"（注释体里还有注释开头符 / 记号不在注释与字符串内），不做语义猜测。
    """
    out = []
    for f in wxss:
        rel = str(f.relative_to(base))
        text = f.read_text(encoding="utf-8")
        for start_line, _start, body, unclosed in _wxss_comment_spans(text):
            if unclosed or "/*" not in body:
                continue
            nested_line = start_line + body[: body.index("/*")].count("\n")
            out.append(
                (
                    rel,
                    nested_line,
                    "注释体里又出现注释开头符（wxss 注释不可嵌套：内层终结符会让本注释提前"
                    "结束，残文被当 CSS → 整个分包渲染失败）",
                )
            )
        masked = _mask_wxss_comments_and_strings(text)
        for m in re.finditer("`", masked):
            out.append(
                (
                    rel,
                    masked[: m.start()].count("\n") + 1,
                    "注释/字符串外出现反引号 `（不是合法 wxss 记号，编译器报 unexpected）",
                )
            )
    return out


def scan_component_fallback(wxss: list[Path], base: Path = MINIAPP):
    """R10: 拿不到 page 变量的组件，「var(--x)」必须带字面兜底。

    E-20260914 根因：custom-tab-bar 渲染在页面树之外，app.wxss 的 page{} 变量
    传不进去 → 全部令牌化后背景/贴纸框/红点集体失效（用户投诉「有的透明有的不透明」）。
    正确写法：var(--x, <原字面值>)。
    """
    out = []
    for f in wxss:
        rel = str(f.relative_to(base))
        if rel not in FALLBACK_REQUIRED:
            continue
        for i, line in enumerate(strip_comments(f.read_text(encoding="utf-8")).splitlines(), 1):
            for m in re.finditer(r"var\(--[a-zA-Z0-9-]+\s*\)", line):
                out.append((rel, i, m.group(0)))
    return out


def scan_selector_var(wxss: list[Path], base: Path = MINIAPP):
    """R11: 选择器位置出现 var() —— 非法选择器，会让整个分包 WXSS 编译失败。

    E-20260914-11 事实：批处理把类名里的 `gold`/`silver` 也做了子串替换，
    `.podium-card.gold` → `.podium-card.var(--gold)` → member-pkg 分包样式编译失败
    → **该分包全部页面白屏**（用户投诉"点击没反应/卡死"的真正根因）。
    R8 只查了"属性名位置"，漏了"选择器位置"，故单列一条。
    """
    out = []
    for f in wxss:
        rel = str(f.relative_to(base))
        for i, line in enumerate(strip_comments(f.read_text(encoding="utf-8")).splitlines(), 1):
            if "{" not in line:
                continue
            sel = line.split("{")[0]
            if sel.strip().startswith("@"):
                continue
            if "var(--" in sel:
                out.append((rel, i, line.strip()[:80]))
    return out


def m_group(line: str) -> str:
    m = RE_FORBIDDEN.search(line)
    return m.group(0) if m else "forbidden"


# R12 基线（2026-09-16 首扫）：**已知悬空类名**，第二批待清；只许减不许增。
# 新增（不在本表）直接 FAIL —— 这条规则专治「设计做完、模板没接」：
#   WXML 写 speed-chip-active，WXSS 定义的是 .speed-chip.active → 选中态永远不亮（用户报障）。
# 清理方式二选一：① 把 WXML 类名改成 WXSS 已有的（多数情况）；② 在页面 wxss 补上样式。
R12_BASELINE: dict[str, tuple[str, ...]] = {
    # 2026-09-16 二批清空：首扫 22 个类名 / 35 处引用全部处理完毕
    # （改错类名 4 处、补设计缺失 10 处、换共享组件 1 处、去冗余类 2 处），基线归零。
    # 规则照旧：新增（不在本表）直接 FAIL —— 本表应保持为空，别再往里加。
}


def _class_tokens_from_attr(raw: str) -> set[str]:
    """从 class="..." 抽出**静态可判**的类名（动态值先剔除，防误报）。

    - 去掉 {{...}} 后的字面 token = 静态类名
    - {{cond ? 'a' : 'b'}} 的分支字面量 = 条件类名；`=== 'x'` 里的比较值**不算**类名
    - `badge-{{cond ? 'paid' : 'x'}}` 这种前缀拼接 = 真实类名 badge-paid；
      **拼接过的那段不再单独出裸类名**（否则 paid/pending/refunded 全是假阳性）
    """
    out: set[str] = set()
    # ① 前缀拼接：xxx-{{...}} → 分支拼上前缀才是真实类名
    for pm in re.finditer(r"([A-Za-z][A-Za-z0-9_\-]*-)\{\{(.*?)\}\}", raw, re.S):
        for b in re.finditer(r"'([A-Za-z][A-Za-z0-9_\-]*)'", pm.group(2)):
            out.add(pm.group(1) + b.group(1))
    # ② 拼接过的那段先挖掉，剩下的 {{...}} 才按条件类名解析
    masked = re.sub(r"[A-Za-z][A-Za-z0-9_\-]*-(\{\{.*?\}\})", " ", raw, flags=re.S)
    cleaned = re.sub(r"[=!]==?\s*['\"][^'\"]*['\"]", " ", masked)
    cleaned = re.sub(r"[=!]==?\s*[^?:\s]+", " ", cleaned)
    cleaned = re.sub(r"[<>]=?\s*[^?:\s]+", " ", cleaned)
    for m in re.finditer(r"'([A-Za-z][A-Za-z0-9_\-]*)'|\"([A-Za-z][A-Za-z0-9_\-]*)\"", cleaned):
        tok = m.group(1) or m.group(2)
        if not tok.endswith("-"):
            out.add(tok)
    static = re.sub(r"\{\{.*?\}\}", " ", masked, flags=re.S)
    for t in re.findall(r"[A-Za-z][A-Za-z0-9_\-]*", static):
        if not t.endswith("-"):
            out.add(t)
    return out


def _wxss_scope(css_paths, seen=None) -> str:
    """把一批 wxss 连同 @import 链拼成一坨文本（类名定义都算在内）。"""
    seen = seen if seen is not None else set()
    text = ""
    for p in css_paths:
        p = Path(p)
        if p in seen or not p.exists():
            continue
        seen.add(p)
        raw = p.read_text(encoding="utf-8")
        text += raw
        for imp in re.findall(r"@import\s+[\"']([^\"']+)[\"']", raw):
            text += _wxss_scope([(p.parent / imp).resolve()], seen)
    return text


def scan_undefined_classes(base: Path = MINIAPP):
    """R12: WXML 里用到的类名必须在该页**作用域内**的 wxss 有定义。

    作用域 = 同目录全部 wxss（含 @import 链）+ app.wxss（含 @import 链）。
    WXSS 是**按页隔离**的，别的页面定义了同名类不算（`.page-bg` 就是这么漏的）。
    只判静态可判类名（见 _class_tokens_from_attr），动态值一律不判，防误报。
    """
    new: list[tuple[str, int, str]] = []
    baseline_hits: list[tuple[str, int, str]] = []
    for wxml in sorted(base.rglob("*.wxml")):
        if "__pycache__" in wxml.parts:
            continue
        rel = str(wxml.relative_to(base))
        scope_css: list[Path] = [base / "app.wxss"]
        if "components" in wxml.parts and (wxml.parent / f"{wxml.stem}.wxss").exists():
            scope_css.append(wxml.parent / f"{wxml.stem}.wxss")
        else:
            scope_css += sorted(wxml.parent.glob("*.wxss"))
        defined = set(re.findall(r"\.([A-Za-z][A-Za-z0-9_\-]*)", _wxss_scope(scope_css)))
        text = wxml.read_text(encoding="utf-8")
        allowed = set(R12_BASELINE.get(rel, ()))
        for m in re.finditer(r'class\s*=\s*"([^"]*)"', text):
            ln = text[: m.start()].count("\n") + 1
            for tok in sorted(_class_tokens_from_attr(m.group(1))):
                if tok in defined:
                    continue
                (baseline_hits if tok in allowed else new).append((rel, ln, tok))
    return new, baseline_hits


# ---------------- R16 类名两端对账（2026-09-23，G2 定标；规则见 docs/15 §15.8）----------------
# 来由：R12 只查「WXML→WXSS」一个方向；反方向（WXSS 定义了、名字对不上/没人用）是盲区——
# 订单类型图标 JS 给 `type1`、WXSS 写 `.order-icon-type1` → **底色从上线起从未生效且无报错**。
#
# R16a 死类名：本页 wxss 定义、但本页 wxml（含插值可判部分）+ js 文本都找不到 → 死样式/名字对不上。
#   基线 = **每文件计数**（首扫实测 725 条 / 26 个文件；逐条列 725 个名字太臃肿，按文件计数等价：
#   同文件新增死类名即超基线 → 红）。**只减不增**；清理单列任务（docs/09 §十二 挂账）。
R16_BASELINE: dict[str, int] = {
    # 2026-09-23 首扫实测（只减不增）；清理见 docs/09 G9。
    # 2026-09-23 口径修正：作用域**镜像 R12**（页面 = 同目录 wxml/js；组件 = 同名）——
    #   原按"同名 wxml/js"配对，把 `refund-apply/` 下 `refund-calc.wxml` 用的 `calc-*` 误判成死类
    #   （照此误删 13 处定义、**被 R12 当场拦下**）；修正后 725 → 714：
    #   refund-apply 67→58 / circle.share 3→2 / circle.profile 2→1。
    # 2026-09-23 G9 清理（两批做完）：725 首扫 → 714（口径修正）→ **72**
    #   （第一批四个大户 286→29；第二批 21 个文件 + 组件；共删选择器 ~500 个、
    #    reader.wxss 27.5KB→10.2KB 等）。**残留 72 条**全部是"与活类共处同一组合选择器"的
    #    （如 `.progress-fill.active`），保守口径不删——它们规则整条还活着，删了要拆选择器。
    "pages/reading-pkg/reader/reader.wxss": 13,
    "pages/member-pkg/checkin/checkin.wxss": 10,
    "pages/order-pkg/benefit-transfer/benefit-transfer.wxss": 9,
    "pages/reading-pkg/book-detail/book-detail.wxss": 9,
    "pages/order-pkg/refund-apply/refund-apply.wxss": 5,
    "pages/order-pkg/reservation/reservation.wxss": 5,
    "pages/reading-pkg/quiz/quiz.wxss": 5,
    "pages/member/member.wxss": 3,
    "pages/order-pkg/order-history/order-history.wxss": 3,
    "pages/order-pkg/withdrawal/withdrawal.wxss": 3,
    "pages/member-pkg/achievement/achievement.wxss": 2,
    "pages/member-pkg/profile-card/profile-card.wxss": 2,
    "pages/login/login.wxss": 1,
    "pages/member-pkg/leaderboard/leaderboard.wxss": 1,
    "pages/reading-pkg/quiz-result/quiz-result.wxss": 1,
}
R16_BASELINE_TOTAL = 72

# R16b JS 提供的类名：`cls:` / `className:` / `class:` 的值必须是**全名**且本页 wxss 有定义。
# 这条直接锁住订单图标那族 bug（前缀留在模板里拼 = 两端对不上，任何静态检查都救不了）。
RE_JS_CLASS_VALUE = re.compile(
    r"\b(?:cls|className|class|extraCls|stateClass|chipCls)\s*:\s*['\"]([^'\"]+)['\"]"
)


RE_WXSS_COMMENT = re.compile(r"/\*.*?\*/", re.S)


def _wxss_defined_classes(path: Path) -> set[str]:
    """单文件定义的类名——**只取选择器区**。

    2026-09-23 修正（R16a 首扫踩的坑）：早先直接在全文上正则 `\\.(\\w+)`，把
    `@import "../x.wxss"` 的 `wxss`、`url(x.png)` 的 `png` 也当成类名（首扫 769 条里混着这类噪声）。
    正确做法：去注释 → 去 @import → 只对「每个 `{` 之前的选择器文本」抽 `.类名`。
    """
    text = RE_WXSS_COMMENT.sub(" ", path.read_text(encoding="utf-8"))
    text = re.sub(r"@import[^;]*;", " ", text)
    out: set[str] = set()
    for m in re.finditer(r"([^{}]*)\{", text):
        out |= set(re.findall(r"\.(-?[A-Za-z_][A-Za-z0-9_\-]*)", m.group(1)))
    return out


def _wxss_scope_files(css_paths, seen=None) -> list[Path]:
    """作用域内的 wxss 文件清单（含 @import 链；与 `_wxss_scope` 同口径）。"""
    seen = seen if seen is not None else set()
    out: list[Path] = []
    for p in css_paths:
        p = Path(p)
        if p in seen or not p.exists():
            continue
        seen.add(p)
        out.append(p)
        raw = p.read_text(encoding="utf-8")
        for imp in re.findall(r"@import\s+[\"']([^\"']+)[\"']", raw):
            out += _wxss_scope_files([(p.parent / imp).resolve()], seen)
    return out


def scan_dead_classes(base: Path = MINIAPP):
    """R16a: 本页 wxss 定义的类，在本页 wxml + js 里都找不到（死类名 / 名字对不上）。

    与 R12 的分工：R12 管「模板用了没样式」，R16a 管「样式写了没人用」——同一族的两端。
    保守口径（宁漏勿误）：**js 文本里出现过该名字即算"用到了"**（样式可能由 setData 拼出来），
    只报"wxml 和 js 两处都查无此名"的类，避免把动态类名误判成死类名。
    """
    out: list[tuple[str, str, str]] = []  # (wxss 相对路径, 类名, 备注)
    for css in sorted(base.rglob("*.wxss")):
        if "__pycache__" in css.parts:
            continue
        rel = str(css.relative_to(base))
        if rel == "app.wxss":
            continue  # 全局样式：跨页共享，按页判"没人用"会整片误报
        own = _wxss_defined_classes(css)  # 只算**本文件**定义的类
        if not own:
            continue
        # 作用域口径必须**镜像 R12**（2026-09-23 教训：此处原先只配同名 wxml/js，而
        # `refund-apply/` 目录下有 `refund-apply.wxml` + `refund-calc.wxml` 两个模板共享该目录
        # wxss → 兄弟模板用的 `calc-*` 被误判成死类，误删 13 处定义，**被 R12 当场拦下**）：
        #   页面 = 同目录全部 wxml/js（WXSS 按目录/页隔离）；组件 = 同名 wxml/js（同 R12 的分支）。
        if "components" in css.parts:
            scope_wxml = [css.with_suffix(".wxml")]
            scope_js = [css.with_suffix(".js")]
        else:
            scope_wxml = sorted(css.parent.glob("*.wxml"))
            scope_js = sorted(css.parent.glob("*.js"))
        used: set[str] = set()
        prefixes: set[str] = set()
        for wxml in scope_wxml:
            if not wxml.exists():
                continue
            text = wxml.read_text(encoding="utf-8")
            for m in re.finditer(r'class\s*=\s*"([^"]*)"', text):
                used |= _class_tokens_from_attr(m.group(1))
                prefixes |= _interp_prefixes(m.group(1))
        js_text = "\n".join(js.read_text(encoding="utf-8") for js in scope_js if js.exists())
        for name in sorted(own - used):
            if any(name.startswith(p) for p in prefixes):
                # 插值前缀（`banner-{{index % 3}}` → `.banner-0/1/2`）：具体变体是否存在
                # 归 check_miniapp_wiring 的 W2 管（2026-10-09，A1-11 配套，两条规则互补）
                continue
            if name in js_text:
                continue  # 保守：JS 里提过就当"可能在用"（动态拼类名）
            out.append((rel, name, "wxml+js 都未引用"))
    return out


def _interp_prefixes(attr: str) -> set[str]:
    """class 属性里"字面量前缀 + 插值"的前缀集合（`banner-{{index % 3}}` → {`banner-`}）。

    R16a 原先把这类定义整片判成死类名——插值的**具体变体**是否存在正是新检查器
    `check_miniapp_wiring.py` W2 的职责（2026-10-09 实测：`banner-0/1/2` 从未定义 →
    无封面卡片底色一直空白；两条规则互补而非重叠）。
    """
    out: set[str] = set()
    parts = re.split(r"\{\{.*?\}\}", attr, flags=re.S)
    if len(parts) < 2:
        return out
    for part in parts[:-1]:
        frag = part.strip().split(" ")[-1] if part.strip() else ""
        if re.fullmatch(r"[A-Za-z][\w-]*-", frag):
            out.add(frag)
    return out


def r16a_over_baseline(findings: list[tuple[str, str, str]]):
    """按**文件**比对 R16_BASELINE：某文件死类名数超过基线即违规（只减不增）。"""
    from collections import Counter

    per = Counter(f for f, _n, _c in findings)
    over = [
        (f, c, R16_BASELINE.get(f, 0)) for f, c in sorted(per.items()) if c > R16_BASELINE.get(f, 0)
    ]
    return over, sum(per.values())


def scan_js_class_names(base: Path = MINIAPP):
    """R16b: JS 以类名身份给出的字符串（cls/className/class 的值），本页 wxss 必须有定义。

    作用域与 R12 同口径（同目录 wxss + app.wxss + @import 链）；WXSS 按页隔离，别的页面定义了不算。
    """
    out: list[tuple[str, int, str]] = []
    for js in sorted(base.rglob("*.js")):
        if "__pycache__" in js.parts or "libs" in js.parts:
            continue
        rel = str(js.relative_to(base))
        text = js.read_text(encoding="utf-8")
        hits = list(RE_JS_CLASS_VALUE.finditer(text))
        if not hits:
            continue
        scope_css: list[Path] = [base / "app.wxss"]
        if "components" in js.parts and (js.with_suffix(".wxss")).exists():
            scope_css.append(js.with_suffix(".wxss"))
        else:
            scope_css += sorted(js.parent.glob("*.wxss"))
        defined: set[str] = set()
        for css in _wxss_scope_files(scope_css):
            defined |= _wxss_defined_classes(css)
        for m in hits:
            # 组合类名（'a b'）按空格拆开逐个判；只判"名字形状"合法的 token，
            # 模板表达式（{{...}}）与路径/枚举不判（防误报）。
            for name in m.group(1).split():
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_\-]*", name):
                    continue
                if name not in defined:
                    out.append((rel, text[: m.start()].count("\n") + 1, name))
    return out


# R13 图标槽位（2026-09-16）：两件事必须机器看得住
#   a) 图标槽位（class 含 icon/emoji）里**不许出现 emoji**——三端渲染不一致、颜色与令牌无关；
#   b) 引用的图标资产必须真的存在（`/icons/ui/x.png` / `icon-name="x"`）。
r"""图标槽位里的 emoji（class 含 icon|emoji 的元素文本里出现 emoji）= 违规。"""
RE_ICON_SLOT_EMOJI = re.compile(
    r'class="[^"]*\b(?:[a-z-]*icon[a-z-]*|[a-z-]*emoji[a-z-]*)\b[^"]*"[^>]*>\s*'
    r"(?P<txt>[^<]{0,40})"
)
# 排版字形白名单：✓ ✕ ★ ☆ ▶ 等在 2600~27BF 区间，但属**设计系统文字符号**
# （`已打卡 ✓`、环形勾叉、星级），不是平台 emoji——不能一并禁掉（R13a 误报源，已实证）。
TYPO_GLYPHS = "\u2713\u2714\u2715\u2716\u2717\u2718\u2605\u2606\u25b6\u25c0\u25b2\u25bc\u25cf\u25cb\u25a0\u25a1\u25c6\u25c7\u203b"
RE_EMOJI = re.compile(
    "[\U0001f000-\U0001faff\u2600-\u27bf\u2b00-\u2bff"
    "\u203c\u2049\u00a9\u00ae\u2122\u2139\u3030\u303d\u3297\u3299]"
)


def scan_icon_emoji(base: Path = MINIAPP):
    """R13a: 图标槽位出现 emoji（含三元表达式里的 emoji 图标）。"""
    out: list[tuple[str, int, str]] = []
    for wxml in sorted(base.rglob("*.wxml")):
        if "__pycache__" in wxml.parts:
            continue
        for i, line in enumerate(wxml.read_text(encoding="utf-8").split("\n"), 1):
            m = RE_ICON_SLOT_EMOJI.search(line)
            if not m:
                continue
            hit = next((c for c in RE_EMOJI.findall(m.group("txt")) if c not in TYPO_GLYPHS), None)
            if hit:
                out.append((str(wxml.relative_to(base)), i, hit))
    return out


def scan_copy_emoji(base: Path = MINIAPP):
    """R13c: **文案层的 emoji**（wxml + js 全量，排除注释与 TYPO_GLYPHS 排版字形）。

    为什么补这条（2026-09-21 目视发现）：R13a 只扫"图标槽位里的**字面量**"，
    emoji 一旦从 JS 数据里来（例：勋章页 `NODE_EMOJI = ['🌱','🌿',...]`、错误组件
    `icons = { error: '😔', network: '📡' }`）或落在非 icon 槽位（`section-title` 里的 🎧/📖），
    检查器**全瞎**——实测全库仍有 31 处 UI emoji 而 R13a 报 0。口径与 R13a 同源：
    图标一律走自家 `/icons/ui/*.png` 资产，排版字形（✓ ✕ ★ ☆ ▶ 等）白名单放行。
    """
    out: list[tuple[str, int, str]] = []
    for f in sorted(list(base.rglob("*.wxml")) + list(base.rglob("*.js"))):
        if "__pycache__" in f.parts or "icons" in f.parts:
            continue
        for i, line in enumerate(f.read_text(encoding="utf-8").split("\n"), 1):
            stripped = line.strip()
            # 注释不算文案（⚠️ 这类出现在说明注释里是允许的）
            if stripped.startswith(("//", "/*", "*")) or stripped.startswith("<!--"):
                continue
            if "<!--" in line and line.index("<!--") < min(
                [line.index(c) for c in RE_EMOJI.findall(line)] or [len(line)]
            ):
                continue
            hit = next((c for c in RE_EMOJI.findall(line) if c not in TYPO_GLYPHS), None)
            if hit:
                out.append((str(f.relative_to(base)), i, hit))
    return out


RE_WXML_MUSTACHE = re.compile(r"\{\{(.*?)\}\}", re.S)
RE_WXML_CALL = re.compile(r"[A-Za-z_$][\w$]*\s*\(")


def _calls_outside_strings(expr: str) -> list[str]:
    """表达式里"不在字符串字面量内"的方法调用。

    必须逐字符走、在 `{{ }}` 内部跳过引号内容：**不能**对整行做字符串剥离
    （WXML 的表达式基本都写在 `class="..."` 这类双引号属性里，整行剥离会把表达式一起剥掉
    —— 2026-09-21 首版就这么写的，S1 自证当场逮到"漏检"）。
    """
    out: list[str] = []
    buf: list[str] = []
    i, n = 0, len(expr)
    while i < n:
        ch = expr[i]
        if ch in "'\"":
            i += 1
            while i < n and expr[i] != ch:
                i += 1
            i += 1
            buf.append("''")  # 字面量整体塌成空串，里面的括号不再算调用
            continue
        buf.append(ch)
        i += 1
    for m in RE_WXML_CALL.finditer("".join(buf)):
        out.append(m.group(0))
    return out


def scan_wxml_calls(base: Path = MINIAPP):
    """R15: WXML `{{ }}` 表达式里禁止方法调用（含 `xxx.indexOf(...)` 这类）。

    WXML 不是 JS——模板表达式只支持受限语法，`indexOf/split/map/...` 一律不可用，
    **静默返回 undefined**，于是 `!== -1` 之类的判断恒真、页面进入错误分支且毫无报错。
    2026-09-21 实锤：护照里程碑判定恒真 → 六枚全显示"已达成"（老版本是全奖杯图标），
    用户问"10 万词成就怎么表现出来"时才发现。判定逻辑要放页面 JS 里算好再绑定。
    """
    out: list[tuple[str, int, str]] = []
    for f in sorted(base.rglob("*.wxml")):
        if "__pycache__" in f.parts:
            continue
        for i, line in enumerate(f.read_text(encoding="utf-8").split("\n"), 1):
            for expr in RE_WXML_MUSTACHE.findall(line):
                for call in _calls_outside_strings(expr):
                    out.append((str(f.relative_to(base)), i, call[:40]))
    return out


def scan_icon_assets(base: Path = MINIAPP):
    """R13b: 图标引用必须落到真实资产（/icons/ui/*.png 与 icon-name）。"""
    have = {p.stem for p in (base / "icons" / "ui").glob("*.png")}
    out: list[tuple[str, int, str]] = []
    for wxml in sorted(base.rglob("*.wxml")):
        if "__pycache__" in wxml.parts:
            continue
        rel = str(wxml.relative_to(base))
        for i, line in enumerate(wxml.read_text(encoding="utf-8").split("\n"), 1):
            for name in re.findall(r'icon-name="([a-z0-9-]+)"', line):
                if name not in have:
                    out.append((rel, i, name))
            for name in re.findall(r"/icons/ui/([a-z0-9-]+)\.png", line):
                if name not in have:
                    out.append((rel, i, name))
            for expr in re.findall(r"/icons/ui/\{\{([^}]*)\}\}\.png", line):
                for name in re.findall(r"'([a-z0-9-]+)'", expr):
                    if name not in have:
                        out.append((rel, i, name))
    return out


def scan_wxml_structure(base: Path = MINIAPP) -> list[tuple[str, int, str]]:
    """R14：wxml 注释必须 `-->` 收尾 + 标签正确闭合（含跨行标签、引号内不识别 `>`）。

    为什么需要：wxml 里写 JS 风格注释 `/* … */` 不会报"注释错"，而是**吞到下一个 -->
    才结束**，于是后面所有标签的配对整体错位，编译器报的行号指向的却是别的地方
    （实测：`activity-detail.wxml:79: expect end-tag view, near block`，
    真凶是第 18 行的 `*/`）。这类错误只在 IDE 里编译才暴露，机械门禁此前完全空白。
    """
    out: list[tuple[str, int, str]] = []
    for wxml in sorted(base.rglob("*.wxml")):
        if "__pycache__" in wxml.parts:
            continue
        rel = str(wxml.relative_to(base))
        src = wxml.read_text(encoding="utf-8")
        n, i, stack = len(src), 0, []

        while i < n:
            if src.startswith("<!--", i):
                end = src.find("-->", i + 4)
                if end == -1:
                    out.append(
                        (
                            rel,
                            src.count("\n", 0, i) + 1,
                            "注释没有用 `-->` 收尾（WXML 注释不是 /* */）",
                        )
                    )
                    break
                # 注释体内出现 */ 是典型误写（外层仍是 --> 收尾时也要报）
                body = src[i + 4 : end]
                if "*/" in body:
                    k = body.index("*/")
                    out.append(
                        (rel, src.count("\n", 0, i + 4 + k) + 1, "注释体内出现 `*/`（应写 `-->`）")
                    )
                i = end + 3
                continue
            if src[i] == "<":
                m = re.match(r"<\s*(/?)([A-Za-z][-\w]*)", src[i:])
                if not m:
                    i += 1
                    continue
                closing, tag = m.group(1), m.group(2)
                j, quote = i + m.end(), None
                while j < n:
                    c = src[j]
                    if quote:
                        if c == quote:
                            quote = None
                    elif c in "\"'":
                        quote = c
                    elif c == ">":
                        break
                    j += 1
                raw = src[i : j + 1]
                if closing:
                    if not stack:
                        out.append(
                            (rel, src.count("\n", 0, i) + 1, f"</{tag}> 多余（没有对应的开标签）")
                        )
                    elif stack[-1][0] != tag:
                        top, tline = stack[-1]
                        out.append(
                            (
                                rel,
                                src.count("\n", 0, i) + 1,
                                f"</{tag}> 与第 {tline} 行 <{top}> 不匹配",
                            )
                        )
                        stack.pop()
                    else:
                        stack.pop()
                elif not raw.rstrip().endswith("/>") and tag not in ("image", "input", "icon"):
                    stack.append((tag, src.count("\n", 0, i) + 1))
                i = j + 1
                continue
            i += 1
        for tag, tline in stack:
            out.append((rel, tline, f"<{tag}> 未闭合"))
    return out


def self_test(tokens: set[str]) -> list[str]:
    """S1 注入自检：对内置违例样本运行检测器，必须全部命中。"""
    failures: list[str] = []
    tmp = Path(tempfile.mkdtemp(prefix="miniapp-style-selftest-"))
    try:
        (tmp / "pages").mkdir(parents=True)
        (tmp / "app.wxss").write_text(
            "page { --accent: #FF6B35; --error: #EF4444; }\n", encoding="utf-8"
        )
        (tmp / "pages/demo.wxss").write_text(
            ".a { color: #123456; }\n.b { color: red; }\n"
            ".empty-text { font-size: 28rpx; }\n.oklchx { color: oklch(0.5 0.1 20); }\n"
            ".imp { color: var(--accent) !important; }\n",
            encoding="utf-8",
        )
        (tmp / "pages/broken.wxss").write_text(
            ".c { var(--surface)-space: nowrap; }\n.d { color: var(--var(--x)); }\n",
            encoding="utf-8",
        )
        (tmp / "pages/demo.wxml").write_text(
            '<view style="color: #123456; display: flex;">x</view>\n'
            "<!-- 好注释：以 --> 收尾 -->\n"
            '<view class="ok"><text>y</text></view>\n',
            encoding="utf-8",
        )
        (tmp / "pages/broken.wxml").write_text(
            "<!-- 坏注释用 */ 收尾 */\n<view><text>x</text></view>\n",
            encoding="utf-8",
        )
        cfg = {"pages": ["pages/demo"], "subPackages": []}
        (tmp / "app.json").write_text(json.dumps(cfg), encoding="utf-8")
        (tmp / "pages/orphan.wxss").write_text(".z { color: #fff; }\n", encoding="utf-8")
        (tmp / "pages/unbalanced.wxss").write_text(
            ".u { color: var(--accent); }\n}\n", encoding="utf-8"
        )
        (tmp / "pages/selvar.wxss").write_text(
            ".podium-card.var(--gold) { color: red; }\n", encoding="utf-8"
        )
        # R17 注入样本（2026-10-25 第十轮 B2 补丁）：注释里再写注释 = wxss 注释嵌套，
        #   内层终结符让注释提前结束，残文（这里还带反引号）被当 CSS —— 真事故就是这个形状。
        #   comment-ok.wxss 是**反例**：正常闭合的注释里出现类名/反引号，一律不该报。
        (tmp / "pages/comment.wxss").write_text(
            ".k { color: var(--accent); }\n"
            "/* 坏：这里嵌了一句 /* 内层 */ 注释，残文里还有反引号 ` 残留 */\n"
            ".m { color: var(--accent); }\n",
            encoding="utf-8",
        )
        (tmp / "pages/comment-ok.wxss").write_text(
            ".n { color: var(--accent); }\n"
            "/* 正常注释：提到 `.toast` 类名、也提到「注释里再写注释」这种说法，都不该报 */\n",
            encoding="utf-8",
        )
        # R18 注入样本（2026-12-02 播放页白屏）：`.layer-page > view` 改写 fixed 背景层定位，
        #   必须命中；同一文件里用类名点名的写法（`.layer-page .content`）不许误报。
        (tmp / "pages/layer.wxss").write_text(
            ".layer-bg { position: fixed; z-index: 0; }\n"
            ".layer-page > view { position: relative; z-index: 1; }\n"
            ".layer-page .content { position: relative; z-index: 1; }\n",
            encoding="utf-8",
        )
        # R12 注入样本：demo.wxss 只定义了 .a/.b，wxml 里故意用 .ghost（悬空）+ .a（正常）
        # 自证夹具里放一个真实存在的图标资产：同时验证"存在的别误报 / 不存在的必须报"
        (tmp / "icons" / "ui").mkdir(parents=True, exist_ok=True)
        (tmp / "icons" / "ui" / "calendar.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (tmp / "pages/emoji.wxml").write_text(
            '<text class="fi-icon">📅</text>\n'
            '<image class="fi-icon" src="/icons/ui/calendar.png" mode="aspectFit" />\n'
            '<empty-state icon-name="nosuchicon" title="x" />\n',
            encoding="utf-8",
        )
        (tmp / "pages/call.wxml").write_text(
            "<view class=\"x {{list.indexOf(item) !== -1 ? 'a' : ''}}\">y</view>\n"
            '<view class="x {{(n + 1) * 2}}">ok</view>\n',  # 第二行是合法算术，不该报
            encoding="utf-8",
        )
        (tmp / "pages/copy.js").write_text(
            "const T = ['\U0001f331', '\U0001f451']\n"  # 违规：JS 文案里的 emoji
            "// \u26a0\ufe0f 注释里的 emoji 不算违规\n"  # 合规：注释
            "const OK = '\u2713 \u2715'\n",  # 合规：排版字形
            encoding="utf-8",
        )
        (tmp / "pages/ghost.wxml").write_text(
            "<view class=\"ghost {{ok ? 'a' : 'missing-cond'}}\">x</view>\n", encoding="utf-8"
        )
        # R16 注入样本（2026-09-23）：r16.wxss 定义两个类、wxml 只用 used-cls
        #   → dead-cls-x 必须被判死（R16a）；used-cls 不许误报
        #   r16.js 给出 cls 值：used-cls 合规 / no-such-cls-zzz 必须判违规（R16b）
        (tmp / "pages/r16.wxss").write_text(
            ".used-cls { color: #fff; }\n.dead-cls-x { color: #fff; }\n", encoding="utf-8"
        )
        (tmp / "pages/r16.wxml").write_text('<view class="used-cls">x</view>\n', encoding="utf-8")
        (tmp / "pages/r16.js").write_text(
            "const t = { cls: 'used-cls' }\nconst u = { cls: 'no-such-cls-zzz' }\n",
            encoding="utf-8",
        )

        app_wxss = tmp / "app.wxss"
        toks = token_values(app_wxss.read_text(encoding="utf-8"))
        wfiles = [
            tmp / "pages/demo.wxss",
            tmp / "pages/orphan.wxss",
            tmp / "pages/broken.wxss",
            tmp / "pages/unbalanced.wxss",
            tmp / "pages/selvar.wxss",
        ]
        colors = scan_colors(app_wxss, wfiles, toks, base=tmp)
        if len(colors) < 4:
            failures.append(f"S1 色值检测漏检: {colors}")
        hard, warn = scan_inline_style(["pages/demo"], base=tmp)
        if not hard:
            failures.append("S1 内联颜色漏检")
        if not warn:
            failures.append("S1 内联布局 WARN 漏检")
        syn = scan_synonyms(wfiles, base=tmp)
        if not syn:
            failures.append("S1 同义类漏检")
        orphans = scan_orphans(["pages/demo"], base=tmp)
        if "pages/orphan.wxss" not in orphans:
            failures.append(f"S1 孤儿漏检: {orphans}")
        forb = scan_forbidden(wfiles, app_wxss, base=tmp)
        if len(forb) < 2:
            failures.append(f"S1 禁项漏检: {forb}")
        syn8 = scan_syntax(wfiles, base=tmp)
        br = scan_brace_structure(wfiles, base=tmp)
        sv = scan_selector_var(wfiles, base=tmp)
        r12_new, _r12_base = scan_undefined_classes(base=tmp)
        r12_hits = {t for _f, _l, t in r12_new}
        if "ghost" not in r12_hits or "missing-cond" not in r12_hits:
            failures.append(f"S1 悬空类名漏检: {r12_new}")
        if "a" in r12_hits:
            failures.append(f"S1 悬空类名误报（.a 在 demo.wxss 已定义）: {r12_new}")
        dead = {(f, n) for f, n, _c in scan_dead_classes(base=tmp)}
        if ("pages/r16.wxss", "dead-cls-x") not in dead:
            failures.append(f"S1 死类名漏检（R16a）: {sorted(dead)}")
        if ("pages/r16.wxss", "used-cls") in dead:
            failures.append("S1 死类名误报（R16a：used-cls 在 wxml 用了）")
        js_cls = {n for _f, _l, n in scan_js_class_names(base=tmp)}
        if "no-such-cls-zzz" not in js_cls:
            failures.append(f"S1 JS 类名未定义漏检（R16b）: {sorted(js_cls)}")
        if "used-cls" in js_cls:
            failures.append("S1 JS 类名误报（R16b：used-cls 在 wxss 已定义）")
        r13e = scan_icon_emoji(base=tmp)
        r13a = scan_icon_assets(base=tmp)
        if not r13e:
            failures.append("S1 图标槽位 emoji 漏检")
        r15 = scan_wxml_calls(base=tmp)
        if len(r15) != 1:
            failures.append(f"S1 WXML 方法调用漏检/误报: {r15}")
        r13c = scan_copy_emoji(base=tmp)
        if not r13c:
            failures.append("S1 文案 emoji 漏检（R13c）")
        if any(
            "// " in (tmp / f).read_text(encoding="utf-8").split("\n")[ln - 1] for f, ln, _c in r13c
        ):
            failures.append(f"S1 文案 emoji 误报（注释行不应计入）: {r13c}")
        if not any(n == "nosuchicon" for _f, _l, n in r13a):
            failures.append(f"S1 图标资产缺失漏检: {r13a}")
        if any(n == "calendar" for _f, _l, n in r13a):
            failures.append("S1 图标资产误报（calendar 存在）")
        # R14（WXML 注释与标签结构）自证：**必须无条件跑**。
        # 第八轮审查 P1-10 实测：这两条原先被嵌在下面 `if not sv:` 里，而夹具确实注入了
        # 非法选择器（`selvar.wxss`）→ `sv` 非空 → 整个 if 块**从不执行**——
        # R14 自证与 R11 自证一起成了死代码（"自证只在检测器已经坏掉时才跑"）。
        if not any("R14" not in d and "注释" in d for _f, _l, d in scan_wxml_structure(tmp)):
            failures.append("S1 WXML 注释违规漏检")
        r14_good = [d for f, _l, d in scan_wxml_structure(tmp) if f.endswith("demo.wxml")]
        if r14_good:
            failures.append(f"S1 WXML 结构误报（好样本）: {r14_good}")
        if not sv:
            failures.append("S1 非法选择器漏检")
        if not br:
            failures.append("S1 花括号结构失衡漏检")
        # R17 自证：坏样本两种形状都要命中（嵌套注释 / 注释外反引号），好样本不许误报。
        # 真事故里这两条是**同一个文件里的同一处**（嵌套 → 残文里的反引号），故必须分开断言，
        # 否则只修好一半（比如只去掉反引号、仍留嵌套）时自证照样绿。
        r17 = scan_wxss_comment_integrity(
            [tmp / "pages/comment.wxss", tmp / "pages/comment-ok.wxss"], base=tmp
        )
        r17_bad = [d for f, _l, d in r17 if f.endswith("comment.wxss")]
        if not any("嵌套" in d for d in r17_bad):
            failures.append(f"S1 注释嵌套漏检（R17）: {r17}")
        if not any("反引号" in d for d in r17_bad):
            failures.append(f"S1 注释外反引号漏检（R17）: {r17}")
        if any(f.endswith("comment-ok.wxss") for f, _l, _d in r17):
            failures.append(f"S1 注释完整性误报（R17：正常注释不该报）: {r17}")
        r18 = scan_element_child_position([tmp / "pages/layer.wxss"], base=tmp)
        if len(r18) != 1 or "> view" not in r18[0][2]:
            failures.append(f"S1 元素通配子选择器漏检/误报（R18）: {r18}")
        if len(syn8) < 2:
            failures.append(f"S1 语法健康漏检: {syn8}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return failures


def main() -> int:
    tokens, _names = load_tokens()
    pages = registered_pages()
    wxss = wxss_files()
    app_wxss = MINIAPP / "app.wxss"

    errors: list[str] = []
    wxml_struct = scan_wxml_structure()

    # S2 空结果自检
    if not pages:
        errors.append("S2 注册页为 0——app.json 解析失败或扫描范围损坏")
    if len(wxss) == 0:
        errors.append("S2 扫描到 0 个 wxss——扫描范围损坏")
    # S3 基线数字下限
    if len(pages) < MIN_PAGES:
        errors.append(f"S3 注册页 {len(pages)} < {MIN_PAGES}——扫描范围异常")
    if len(wxss) < MIN_WXSS:
        errors.append(f"S3 wxss {len(wxss)} < {MIN_WXSS}——扫描范围异常")
    # S1 注入自检
    st = self_test(tokens)
    errors.extend(st)

    colors = scan_colors(app_wxss, wxss, tokens)
    inline_hard, inline_warn = scan_inline_style(pages)
    syn = scan_synonyms(wxss)
    orphans = scan_orphans(pages)
    json_bad = scan_json(pages, tokens)
    canon_hard, canon_warn = scan_canonical(wxss)
    forb = scan_forbidden(wxss, app_wxss)
    elem_pos = scan_element_child_position(wxss)
    syntax = scan_syntax(wxss)
    braces = scan_brace_structure(wxss)
    comment_bad = scan_wxss_comment_integrity(wxss)
    nofb = scan_component_fallback(wxss)
    selv = scan_selector_var(wxss)
    undef_new, undef_base = scan_undefined_classes()
    dead_cls = scan_dead_classes()
    dead_over, dead_total = r16a_over_baseline(dead_cls)
    js_cls_bad = scan_js_class_names()
    icon_emoji = scan_icon_emoji()
    copy_emoji = scan_copy_emoji()
    wxml_calls = scan_wxml_calls()
    icon_asset = scan_icon_assets()

    n_token_equal = sum(1 for c in colors if c[3] == "token-equal")
    n_true_split = sum(1 for c in colors if c[3] == "true-split")
    n_func = sum(1 for c in colors if c[3] == "func")
    n_named = sum(1 for c in colors if c[3] == "named")

    print("=" * 64)
    print("check_miniapp_style — 小程序风格基准机械门禁")
    print(f"基线数字: 注册页 {len(pages)} / wxss {len(wxss)} / 令牌值 {len(tokens)} 个")
    print(
        f"R1 裸色值: {len(colors)} 处（值=令牌 {n_token_equal} | "
        f"真割裂 {n_true_split} | 色函数 {n_func} | 具名色 {n_named}）"
    )
    print(f"R2 内联样式: 违规 {len(inline_hard)} / 布局 WARN {len(inline_warn)}")
    print(f"R3 同义类重复定义: {len(syn)}")
    print(f"R4 孤儿文件: {len(orphans)}")
    print(f"R5 JSON 值域/禁设: {len(json_bad)}")
    print(f"R6 规范令牌名: 违规 {len(canon_hard)} / WARN {len(canon_warn)}")
    print(f"R7 禁项: {len(forb)}")
    print(f"R18 元素通配子选择器改写定位（白屏形态）: {len(elem_pos)}")
    print(f"R8 样式语法: {len(syntax)}")
    print(f"R9 花括号结构: {len(braces)}")
    print(f"R10 组件变量兜底: {len(nofb)}")
    print(f"R11 非法选择器(选择器位置 var): {len(selv)}")
    print(f"R13 图标槽位 emoji: {len(icon_emoji)} / 图标资产缺失: {len(icon_asset)}")
    print(f"R13c 文案 emoji（wxml+js 全量，注释与排版字形除外）: {len(copy_emoji)}")
    print(f"R15 WXML 表达式方法调用（应为 0，判定逻辑放 JS）: {len(wxml_calls)}")
    print(f"R14 WXML 结构: 违规 {len(wxml_struct)}")
    n_base = sum(len(v) for v in R12_BASELINE.values())
    print(
        f"R12 悬空类名(WXML 用到、本页 wxss 无定义): 新违规 {len(undef_new)} / "
        f"基线待清 {n_base} 个类名（命中 {len(undef_base)} 处引用，只许减）"
    )
    print(
        f"R16a 死类名(本页 wxss 定义、wxml+js 都没用): 违规文件 {len(dead_over)} / "
        f"待清总量 {dead_total}（基线 {R16_BASELINE_TOTAL}，只许减）"
    )
    print(f"R16b JS 提供的类名(本页 wxss 必须有定义): 违规 {len(js_cls_bad)}")
    print(f"豁免白名单: {len(WHITELIST)} 条（初始 0 条，遇一例议一例）")
    for suffix, pattern, reason, date in WHITELIST:
        print(f"  - {suffix} /{pattern}/ {reason} ({date})")

    def dump(title: str, rows, limit: int = 200) -> None:
        if not rows:
            return
        print(f"--- {title}（前 {min(len(rows), limit)} 条）---")
        for r in rows[:limit]:
            print("  ", r)

    dump(
        "R1 真割裂（值不在令牌集，优先修）",
        [(f, ln, v, k) for f, ln, v, k in colors if k == "true-split"],
    )
    dump(
        "R1 仅需令牌化（值=令牌）", [(f, ln, v, k) for f, ln, v, k in colors if k == "token-equal"]
    )
    dump("R1 色函数/具名色", [(f, ln, v, k) for f, ln, v, k in colors if k in ("func", "named")])
    dump("R2 内联颜色/尺寸违规", inline_hard)
    dump("R2 内联布局 WARN", inline_warn)
    dump("R3 同义类", syn)
    dump("R4 孤儿文件", orphans)
    dump("R5 JSON", json_bad)
    dump("R6 违规", canon_hard)
    dump("R6 WARN", canon_warn)
    dump("R7 禁项", forb)
    dump("R18 元素通配子选择器（`X > view` 改写定位 → 整页白屏形态）", elem_pos)
    dump("R8 样式语法", syntax)
    dump("R9 花括号结构", braces)
    dump("R17 注释完整性（注释嵌套/注释外反引号 → 整包渲染失败）", comment_bad)
    dump("R10 组件缺字面兜底", nofb)
    dump("R11 非法选择器", selv)
    dump("R12 悬空类名（新违规，必须修）", undef_new)
    dump("R16b JS 提供的类名在本页 wxss 无定义（端上静默不生效）", js_cls_bad)
    dump(
        "R16a 死类名待清（按文件计数基线，只减不增；清理见 docs/09 §十二）",
        sorted(dead_cls, key=lambda r: r[0])[:24],
    )
    dump("R13a 图标槽位 emoji（必须换 /icons/ui 资产）", icon_emoji)
    dump("R13c 文案 emoji（图标走 /icons/ui 资产；排版字形白名单除外）", copy_emoji)
    dump("R15 WXML 表达式里的方法调用（判定逻辑必须放 JS）", wxml_calls)
    dump("R13b 图标资产缺失", icon_asset)
    dump("R14 WXML 结构（注释/标签必须闭合）", wxml_struct)

    for f, ln, d in braces:
        errors.append(f"R9 {f}:{ln} 结构非法 {d}")
    for f, ln, d in comment_bad:
        errors.append(f"R17 {f}:{ln} {d}")
    for f, ln, d in selv:
        errors.append(f"R11 {f}:{ln} 非法选择器（选择器位置出现 var）: {d}")
    for f, ln, d in undef_new:
        errors.append(f"R12 {f}:{ln} 悬空类名 .{d}（WXML 用到但本页 wxss 无定义）")
    for f, got, limit in dead_over:
        errors.append(
            f"R16a {f}: 死类名 {got} 处 > 基线 {limit}（本页 wxss 定义了但 wxml+js 都没用；只减不增）"
        )
    for f, ln, name in js_cls_bad:
        errors.append(f"R16b {f}:{ln} JS 提供的类名 .{name} 在本页 wxss 无定义（端上会静默不生效）")
    for f, ln, ch in icon_emoji:
        errors.append(f"R13a {f}:{ln} 图标槽位里是 emoji {ch!r}（改用 /icons/ui/*.png）")
    for f, ln, name in icon_asset:
        errors.append(f"R13b {f}:{ln} 图标资产不存在: {name}")
    for f, ln, expr in wxml_calls:
        errors.append(f"R15 {f}:{ln} WXML 表达式里调了方法: {expr}")
    for f, ln, ch in copy_emoji:
        errors.append(
            f"R13c {f}:{ln} 文案里是 emoji {ch!r}（图标改用 /icons/ui/*.png；排版字形白名单除外）"
        )
    for f, ln, d in wxml_struct:
        errors.append(f"R14 {f}:{ln} WXML 结构: {d}")
    for f, ln, sel in elem_pos:
        errors.append(
            f"R18 {f}:{ln} `{sel}` 用元素通配子选择器设置 position/z-index"
            "（会压过组件的类规则，典型后果是 fixed 背景层掉回文档流 → 整页白屏）；改用类名点名"
        )
    for f, ln, d in nofb:
        errors.append(f"R10 {f}:{ln} 组件变量缺字面兜底 {d}")
    for f, ln, v, _k in colors:
        errors.append(f"R1 {f}:{ln} 裸色值 {v}")
    for f, ln, d in inline_hard:
        errors.append(f"R2 {f}:{ln} 内联样式 {d}")
    for f, ln, d in syn:
        errors.append(f"R3 {f}:{ln} 同义类 {d}")
    for f in orphans:
        errors.append(f"R4 孤儿文件 {f}")
    for f, _l, d in json_bad:
        errors.append(f"R5 {f} {d}")
    for f, ln, d in canon_hard:
        errors.append(f"R6 {f}:{ln} {d}")
    for f, ln, d in forb:
        errors.append(f"R7 {f}:{ln} {d}")
    for f, _l, d in syntax:
        errors.append(f"R8 {f} {d}")
    errors.extend(st)

    print("=" * 64)
    print("⚠ 本检查器不能替代目视：遮挡/覆盖/错位仍需截图证据。")
    if errors:
        print(f"FAIL: {len(errors)} 项违规")
        return 1
    print("PASS: 风格基准全零")
    return 0


if __name__ == "__main__":
    # `--self-test`：只跑 S1 注入自检（gate 会先跑它，再跑主流程——第八轮审查 P1-10）
    if "--self-test" in sys.argv:
        _tokens, _ = load_tokens()
        _fails = self_test(_tokens)
        if _fails:
            print("FAIL(S1): " + "；".join(_fails))
            sys.exit(1)
        print(
            "✓ S1 注入自检通过（色值/内联/同义/孤儿/禁项/悬空类名/语法/花括号/注释完整性/选择器/WXML 结构/元素通配子定位全命中）"
        )
        sys.exit(0)
    sys.exit(main())
