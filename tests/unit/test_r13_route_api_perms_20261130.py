# tests/unit/test_r13_route_api_perms_20261130.py — 路由门 vs 它真正调用的 API（R13）
"""专家复审 R13：`permissions.ts` 的检查器只验「码是不是真的存在 / 真被后端引用」，
**不验这个码是否管得住该页面实际调用的接口**。

现状为什么还安全：两个角色（超管 / staff）目前没有"看得见页面、但主接口 403"的组合。
但机制上没人拦——把某个页面挂到 `member.manage`、而它的主接口悄悄改成 `config.update`
（仅超管），staff 照样看得见菜单、点进去一片 403，正是 P2-58 那一族回归。

本文件把「路由 → 页面 → 实际调用的 API → 后端权限」这条链机械对齐，三条判据：
  ① **端点必须真实存在**：页面调用的每个 (方法, 路径) 都能在后端找到（方法不匹配也算错）。
     本批就靠它抓到一处**真缺陷**：`apiGetChild` 一直在调 `GET /members/children/{id}`，
     而后端只有同名路径的 PUT/DELETE —— 成长页的通知深链实际落到 405。
  ② **路由码必须有据**：路由的权限码必须由该页面的某个端点声明（否则就是"随手指定的门"）；
     超管专属页面（端点全 `require_super_admin`）允许用 `SUPER_ADMIN_ONLY_PERMISSIONS` 里的码。
  ③ **staff 可进的页面上，仅超管的动作必须有 UI 门**：页面里要能查到 `hasPermission(..., "<码>")`
     或超管角色判断（`superadmin` / `isSuperAdmin`）。
     ⚠ 口径限定：这只是"代码里有门"的机械证据，**按钮是否真的藏起来仍以目视为准**。

技术约束：主要判据全程静态解析（不 import FastAPI app）——权限图的自洽性不该因为某个
router 正在改就无法运行；只有最后一条"新端点真的接线了"用 TestClient 打一发。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.domain.admin.service import (  # noqa: E402
    STAFF_PERMISSIONS,
    SUPER_ADMIN_ONLY_PERMISSIONS,
)

ADMIN_WEB = ROOT / "admin-web/src"
APP_TSX = ADMIN_WEB / "App.tsx"
PERMISSIONS_TS = ADMIN_WEB / "permissions.ts"
MAIN_PY = ROOT / "backend/main.py"

_META_ROW = re.compile(r'\{\s*path:\s*"([^"]+)",\s*perm:\s*"([A-Za-z_][A-Za-z_.]*)"\s*\}')
_GATE_CALL = re.compile(r'gate\(\s*"([^"]+)"\s*,\s*<(\w+)')
_PAGE_IMPORT = re.compile(r'import\s+(\w+)\s+from\s+"\./pages/([\w/]+)"')
_ROUTE_DECORATOR = re.compile(r"@router\.(get|post|put|patch|delete)\(", re.IGNORECASE)
_PATH_LITERAL = re.compile(r'"([^"]*)"')
_PERM_CALL = re.compile(r'require_perm(?:_or_query_token)?\(\s*"([A-Za-z_][A-Za-z_.]*)"')
_SUPER_CALL = re.compile(r"require_super_admin\(")
_API_FUNC = re.compile(r"export\s+(?:function|const)\s+(\w+)")
_API_PATH = re.compile(r"/api/admin[^`\"'\s?]*")
_METHOD_HINT = re.compile(r'method:\s*"(GET|POST|PUT|PATCH|DELETE)"')
_XHR_METHOD = re.compile(r'xhr\.open\(\s*"(GET|POST|PUT|PATCH|DELETE)"')
_HAS_PERM = re.compile(r'hasPermission\(\s*[^,]+,\s*"([A-Za-z_][A-Za-z_.]*)"')
_ROLE_GATE = re.compile(r"superadmin|isSuperAdmin|isSuper\b")
#: 服务端下发的只读标记也算"有门"（通知中心就是这种：`data.read_only` → 隐藏「标记已处理」）
_READONLY_GATE = re.compile(r"read_?only", re.IGNORECASE)
#: 批 290C（P1-17 / S666）：布尔门（`if (!canRestore) return` / `canOps && <Panel/>`）也算局部 UI 门
_BOOL_GATE = re.compile(r"!\s*can[A-Z]\w*|\bcan[A-Z]\w*\s*&&")


def _norm_path(raw: str) -> str:
    """`/activities/{activity_id}` 与 `/activities/${id}` 归一到 `/activities/{}`。"""
    path = raw.split("?", 1)[0]
    path = re.sub(r"\$\{[^}]*\}", "{}", path)
    path = re.sub(r"\{[^}]*\}", "{}", path)
    return path.rstrip("/") or "/"


def _admin_router_files() -> list[Path]:
    """main.py 里 `include_router(<var>, prefix="/api/admin")` 的 `<var>` → 真实模块文件。"""
    main_src = MAIN_PY.read_text(encoding="utf-8")
    included = set(re.findall(r'include_router\(\s*(\w+)\s*,\s*prefix="/api/admin"\)', main_src))
    assert included, "main.py 里抽不出 /api/admin 的 include_router（抽取器被改坏 = 判据恒绿）"
    module_of: dict[str, str] = {}
    for module, var in re.findall(
        r"from\s+(backend[\w.]+)\s+import\s+router\s+as\s+(\w+)", main_src
    ):
        module_of[var] = module
    files: list[Path] = []
    for var in sorted(included):
        module = module_of.get(var)
        assert module, f"{var} 没有对应的 `from ... import router as {var}` 行"
        path = ROOT / (module.replace(".", "/") + ".py")
        assert path.exists(), f"{module} 对应的文件不存在：{path}"
        files.append(path)
    return files


def _backend_routes() -> dict[tuple[str, str], frozenset[str]]:
    """(方法, 归一路径) → 该端点声明的权限码集合（`*` = 仅超管）。"""
    routes: dict[tuple[str, str], frozenset[str]] = {}
    for path in _admin_router_files():
        src = path.read_text(encoding="utf-8")
        hits = list(_ROUTE_DECORATOR.finditer(src))
        for idx, hit in enumerate(hits):
            method = hit.group(1).upper()
            end = hits[idx + 1].start() if idx + 1 < len(hits) else len(src)
            block = src[hit.start() : end]
            literal = _PATH_LITERAL.search(src, hit.end())
            assert literal, f"{path.name} 里 {method} 装饰器没有路径字面量"
            url = "/api/admin" + literal.group(1)
            perms = set(_PERM_CALL.findall(block))
            if _SUPER_CALL.search(block):
                perms.add("*")
            routes[(method, _norm_path(url))] = frozenset(perms)
    assert len(routes) >= 40, f"只解析到 {len(routes)} 个管理端路由，明显偏少（抽取器有问题）"
    return routes


def _extract_api_path(block: str) -> str | None:
    """从一个 api 函数体里取出 `/api/admin...` 路径模板并归一。

    两种干扰都要处理：① `?${qs}` / `${token}` 之类的查询尾巴；② `${id}` 这类路径参数
    与 `${kind}-media` 这种"参数+固定后缀"的段。
    """
    start = block.find("/api/admin")
    if start < 0:
        return None
    end = start
    while end < len(block) and block[end] not in "`\"' \n\t?":
        end += 1
    raw = block[start:end]
    # 模板里 `${...}` 可能被上面的截断切成半截（例如 `${qs ? ...}` 停在空白处）
    if "${" in raw and "}" not in raw[raw.rindex("${") :]:
        raw = raw[: raw.rindex("${")].rstrip("/")
    raw = re.sub(r"\$\{([^}]*)\}", r"{\1}", raw)
    return _norm_path(raw)


def _api_functions() -> dict[str, set[tuple[str, str]]]:
    """api 函数名 → {(方法, 归一路径)}。"""
    out: dict[str, set[tuple[str, str]]] = {}
    for path in sorted((ADMIN_WEB / "api").glob("*.ts")):
        if path.name in {"schema.d.ts", "client.ts"}:
            continue
        src = path.read_text(encoding="utf-8")
        hits = list(_API_FUNC.finditer(src))
        for idx, hit in enumerate(hits):
            end = hits[idx + 1].start() if idx + 1 < len(hits) else len(src)
            block = src[hit.start() : end]
            api_path = _extract_api_path(block)
            if not api_path:
                continue
            # 方法判定：显式 `method: "X"` → 用它；XHR 上传 helper（`uploadWithProgress`）→ POST；
            # 其余 `request()` 默认 GET（与 client.ts 一致）。
            method_match = _METHOD_HINT.search(block) or _XHR_METHOD.search(block)
            if method_match:
                method = method_match.group(1)
            elif "uploadWithProgress(" in block:
                method = "POST"
            else:
                method = "GET"
            out.setdefault(hit.group(1), set()).add((method, api_path))
    assert len(out) >= 40, f"只解析到 {len(out)} 个 api 函数，明显偏少（抽取器有问题）"
    return out


def _path_pattern(path: str) -> re.Pattern[str]:
    """把归一后的路径变成正则：`{}`（含 `xx{}`、`{}-media`）匹配任意单段。"""
    parts = [
        seg.replace("{}", "[^/]+") if "{}" in seg else re.escape(seg) for seg in path.split("/")
    ]
    return re.compile("^" + "/".join(parts) + "$")


def _match_perms(
    backend: dict[tuple[str, str], frozenset[str]], method: str, path: str
) -> tuple[frozenset[str] | None, list[str]]:
    """→ (权限集合, 同路径的其它方法)。只认**方法也对**的匹配——方法错本身就是要报的缺陷。

    2026-12-11（279b CI）：字面路径必须优先于动态 `{}` 匹配。原实现把
    `GET /books/purge-preview`（超管）与 `GET /books/{book_id}`（book.manage）
    都算进 `/books/{}` 的候选并合并权限，导致 `/books/:id` 页面被误判“需要超管门”。
    """
    pattern = _path_pattern(path)
    candidates = [(m, p) for (m, p) in backend if pattern.match(p)]
    # 字面路径（或同一归一化 `{}` 形状）精确命中时，不再混入同形状的其它字面路由
    exact_path = [key for key in candidates if key[1] == path]
    if exact_path:
        exact = [key for key in exact_path if key[0] == method]
        if exact:
            perms: set[str] = set()
            for key in exact:
                perms |= backend[key]
            return frozenset(perms), sorted({m for m, _ in exact_path})
        return None, sorted({m for m, _ in exact_path})
    exact = [key for key in candidates if key[0] == method]
    if exact:
        perms: set[str] = set()
        for key in exact:
            perms |= backend[key]
        return frozenset(perms), sorted({m for m, _ in candidates})
    return None, sorted({m for m, _ in candidates})


def _route_components() -> dict[str, str]:
    pairs = _GATE_CALL.findall(APP_TSX.read_text(encoding="utf-8"))
    assert pairs, 'App.tsx 里抽不出 `gate("/path", <Component />)`（抽取器被改坏 = 判据恒绿）'
    return dict(pairs)


def _component_files() -> dict[str, Path]:
    import_map = dict(_PAGE_IMPORT.findall(APP_TSX.read_text(encoding="utf-8")))
    out: dict[str, Path] = {}
    for component, rel in import_map.items():
        path = ADMIN_WEB / "pages" / f"{rel}.tsx"
        assert path.exists(), f"页面文件不存在：{path}"
        out[component] = path
    return out


_LOCAL_FROM = re.compile(r'from\s+"(\.[^"]+)"')
_LOCAL_SIDE_EFFECT = re.compile(r'import\s+"(\.[^"]+)"')
_API_IMPORT = re.compile(r'import\s+\{([^}]*)\}\s+from\s+"([^"]*/api/[\w.-]+)"')
_API_NS_IMPORT = re.compile(r'import\s+\*\s+as\s+(\w+)\s+from\s+"([^"]*/api/[\w.-]+)"')


def _resolve_local(base: Path, spec: str) -> Path | None:
    """把相对 import 解析成 admin-web/src 内的真实源码文件（不含 api/ 与 .d.ts）。"""
    raw = (base.parent / spec).resolve()
    candidates = [raw, Path(f"{raw}.ts"), Path(f"{raw}.tsx"), raw / "index.ts", raw / "index.tsx"]
    for cand in candidates:
        if not cand.is_file():
            continue
        try:
            rel = cand.relative_to(ADMIN_WEB)
        except ValueError:
            return None
        if cand.suffix == ".d.ts" or "/api/" in cand.as_posix():
            return None
        # 只跟页面/组件树；不把 hooks/auth/theme 等共享基础设施里的 API 记到每个页面头上
        if not rel.parts or rel.parts[0] not in {"pages", "components"}:
            return None
        return cand
    return None


def _reachable_sources(page_file: Path) -> list[Path]:
    """页面 + 递归 import 的本地子组件源码（批 285：R13 原只扫 page 文件）。"""
    out: list[Path] = []
    seen: set[Path] = set()
    stack = [page_file]
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        out.append(current)
        src = current.read_text(encoding="utf-8")
        for spec in _LOCAL_FROM.findall(src) + _LOCAL_SIDE_EFFECT.findall(src):
            target = _resolve_local(current, spec)
            if target is not None and target not in seen:
                stack.append(target)
    return out


def _page_sources(files: dict[str, Path]) -> dict[str, str]:
    """页面组件 → 页面 + 全部本地子组件源码拼接（UI 门检查看整个组件树）。"""
    return {
        component: "\n".join(f.read_text(encoding="utf-8") for f in _reachable_sources(page_file))
        for component, page_file in files.items()
    }


def _page_endpoints(files: dict[str, Path]) -> dict[str, set[tuple[str, str]]]:
    """页面组件 → 它（及本地子组件）调用的 (方法, 路径)。"""
    api = _api_functions()
    pages: dict[str, set[tuple[str, str]]] = {}
    for component, page_file in files.items():
        used: set[tuple[str, str]] = set()
        for src_file in _reachable_sources(page_file):
            src = src_file.read_text(encoding="utf-8")
            named: set[str] = set()
            for names, _mod in _API_IMPORT.findall(src):
                named.update(
                    n.strip().split(" as ")[-1].strip() for n in names.split(",") if n.strip()
                )
            namespaces = [ns for ns, _mod in _API_NS_IMPORT.findall(src)]
            for fn in named:
                if fn in api and re.search(rf"\b{re.escape(fn)}\s*\(", src):
                    used |= api[fn]
            for ns in namespaces:
                for fn, endpoints in api.items():
                    if re.search(rf"\b{re.escape(ns)}\.{re.escape(fn)}\s*\(", src):
                        used |= endpoints
        pages[component] = used
    assert len(pages) >= 15, f"只解析到 {len(pages)} 个页面组件（抽取器有问题）"
    return pages


def _staff() -> frozenset[str]:
    return frozenset(STAFF_PERMISSIONS)


def _super_only_codes(required: set[str]) -> set[str]:
    """页面端点上"staff 拿不到"的码（`*` 与 SUPER_ADMIN_ONLY 两类）。"""
    staff = _staff()
    return {c for c in required if c == "*" or c not in staff}


def _problems(
    route: str,
    perm: str,
    endpoints: set[tuple[str, str]],
    backend: dict[tuple[str, str], frozenset[str]],
    page_src: str,
) -> list[str]:
    """一条路由的三类问题（空 = 通过）。"""
    problems: list[str] = []
    required: set[str] = set()
    for method, path in sorted(endpoints):
        perms, other_methods = _match_perms(backend, method, path)
        if perms is None:
            problems.append(
                f"调用了后端不存在的端点：{method} {path}"
                + (f"（同路径只有 {other_methods}）" if other_methods else "")
            )
            continue
        required |= perms

    # ② 路由码必须有据：出现在某个端点的声明里；或该页端点全为超管专属、码在超管目录里
    grounded = perm in required
    if not grounded and required == {"*"}:
        grounded = perm in SUPER_ADMIN_ONLY_PERMISSIONS
    if not grounded:
        problems.append(
            f"路由码 {perm} 不是该页任何端点声明的权限（页面端点需要 {sorted(required)}）"
        )

    # ③ staff 能进的页面，超管专属动作必须有 UI 门
    if perm in _staff():
        ungated = []
        has_any_gate = bool(_ROLE_GATE.search(page_src) or _READONLY_GATE.search(page_src))
        for code in sorted(_super_only_codes(required)):
            if code == "*":
                if not has_any_gate:
                    ungated.append("*（超管专属端点）")
                continue
            if code not in set(_HAS_PERM.findall(page_src)) and not has_any_gate:
                ungated.append(code)
        if ungated:
            problems.append(f"staff 可进但页面缺少这些动作的 UI 门：{ungated}")
    return problems


def _ungated_super_sources(component: str, page_file: Path, backend) -> list[str]:
    """批 290C（P1-17 / S666）：按**源码文件**检查超管 API 调用点是否有局部 UI 门。

    原先 ③ 只看整棵组件树拼接源码：页面里任意位置出现 `superadmin` 就放行所有超管动作，
    子组件新增一个超管接口不会被判红。现在要求调用超管端点的**那个文件**自己有门
    （角色门 / hasPermission 对应码 / 布尔门 `!canXxx` / `canXxx &&`）。
    """
    api = _api_functions()
    staff = _staff()
    admin = set(SUPER_ADMIN_ONLY_PERMISSIONS)
    out: list[str] = []
    for src_file in _reachable_sources(page_file):
        src = src_file.read_text(encoding="utf-8")
        named: set[str] = set()
        for names, _mod in _API_IMPORT.findall(src):
            named.update(n.strip().split(" as ")[-1].strip() for n in names.split(",") if n.strip())
        namespaces = [ns for ns, _mod in _API_NS_IMPORT.findall(src)]
        used: set[tuple[str, str]] = set()
        for fn in named:
            if fn in api and re.search(rf"\b{re.escape(fn)}\s*\(", src):
                used |= api[fn]
        for ns in namespaces:
            for fn, endpoints in api.items():
                if re.search(rf"\b{re.escape(ns)}\.{re.escape(fn)}\s*\(", src):
                    used |= endpoints
        has_role = bool(
            _ROLE_GATE.search(src) or _READONLY_GATE.search(src) or _BOOL_GATE.search(src)
        )
        has_perms = set(_HAS_PERM.findall(src))
        missing: set[str] = set()
        for method, path in sorted(used):
            perms, _other = _match_perms(backend, method, path)
            if not perms:
                continue
            for code in perms:
                if code != "*" and code in staff:
                    continue
                if code == "*":
                    ok = has_role or bool(has_perms & admin)
                else:
                    ok = has_role or code in has_perms
                if not ok:
                    missing.add(code)
        if missing:
            rel = src_file.relative_to(ADMIN_WEB)
            out.append(f"{component} / {rel}: 超管动作缺局部 UI 门 {sorted(missing)}")
    return out


def test_every_page_api_exists_in_backend() -> None:
    """① 页面调用的每个端点都必须真实存在（方法也要对）。"""
    backend = _backend_routes()
    pages = _page_endpoints(_component_files())
    routes = _route_components()
    failures: dict[str, list[str]] = {}
    for route, component in routes.items():
        missing = []
        for method, path in sorted(pages[component]):
            perms, other_methods = _match_perms(backend, method, path)
            if perms is None:
                missing.append(
                    f"{method} {path}"
                    + (f"（同路径只有 {other_methods}）" if other_methods else "")
                )
        if missing:
            failures[route] = missing
    assert not failures, "这些页面调用了后端不存在的端点：\n" + "\n".join(
        f"  {route}（{component}）: {missing}" for route, missing in sorted(failures.items())
    )


def test_route_perm_is_grounded_and_switches_are_gated() -> None:
    """②③ 路由码有据 + staff 页面上的超管动作有 UI 门。"""
    backend = _backend_routes()
    files = _component_files()
    pages = _page_endpoints(files)
    sources = _page_sources(files)
    routes = _route_components()
    failures: dict[str, list[str]] = {}
    for route, perm in _META_ROW.findall(PERMISSIONS_TS.read_text(encoding="utf-8")):
        component = routes.get(route)
        assert component, f"路由 {route} 在 App.tsx 里找不到对应组件"
        problems = _problems(route, perm, pages[component], backend, sources[component])
        # 批 290C（P1-17）：staff 可进的页面再按源码文件核局部 UI 门
        if perm in _staff():
            page_file = files.get(component)
            if page_file is not None:
                problems.extend(_ungated_super_sources(component, page_file, backend))
        if problems:
            failures[route] = problems
    assert not failures, "路由门与页面接口对不上：\n" + "\n".join(
        f"  {route}: {problems}" for route, problems in sorted(failures.items())
    )


def test_violation_detector_has_teeth() -> None:
    """注入式自证：三类问题（端点不存在 / 码无据 / staff 页缺 UI 门）都必须报得出来。"""
    backend = {
        ("GET", "/api/admin/x"): frozenset({"member.manage"}),
        ("POST", "/api/admin/reset"): frozenset({"*"}),
    }
    ok = _problems("p", "member.manage", {("GET", "/api/admin/x")}, backend, "")
    assert ok == [], ok
    # 端点不存在（含"同路径方法不对"的提示）
    missing = _problems("p", "member.manage", {("POST", "/api/admin/x")}, backend, "")
    assert any("不存在的端点" in p and "同路径只有" in p for p in missing), missing
    # 路由码无据
    ungrounded = _problems("p", "borrow.operate", {("GET", "/api/admin/x")}, backend, "")
    assert any("不是该页任何端点声明" in p for p in ungrounded), ungrounded
    # staff 页 + 超管端点 + 无 UI 门
    ungated = _problems(
        "p", "member.manage", {("GET", "/api/admin/x"), ("POST", "/api/admin/reset")}, backend, ""
    )
    assert any("UI 门" in p for p in ungated), ungated
    # 同样的页面，给了角色门 → 通过
    gated = _problems(
        "p",
        "member.manage",
        {("GET", "/api/admin/x"), ("POST", "/api/admin/reset")},
        backend,
        "const isSuperAdmin = user?.role === 'superadmin'",
    )
    assert gated == [], gated
    # 字面路径优先：`/books/purge-preview` 是超管，不能被 `/books/{}` 的 book.manage 稀释
    literal_backend = {
        ("GET", "/api/admin/books/purge-preview"): frozenset({"*"}),
        ("GET", "/api/admin/books/{}"): frozenset({"book.manage"}),
    }
    assert _match_perms(literal_backend, "GET", "/api/admin/books/purge-preview")[0] == {"*"}
    assert _match_perms(literal_backend, "GET", "/api/admin/books/{}")[0] == {"book.manage"}


def test_child_detail_endpoint_is_wired(client, admin_headers) -> None:
    """本批判据扫出的真缺陷：`GET /api/admin/members/children/{id}` 必须先接上线。

    修前该路径只有 PUT/DELETE → 前端 `apiGetChild` 落到 405（成长页通知深链永远失败）。
    """
    anon = client.get("/api/admin/members/children/1")
    assert anon.status_code == 401, anon.text
    authed = client.get("/api/admin/members/children/999999", headers=admin_headers)
    assert authed.status_code == 404, authed.text
