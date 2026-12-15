#!/usr/bin/env python
"""机密泄漏门禁（X-01，2026-12-06 终审 P0）。

## 为什么需要
终审实证：生产超管口令的字面量出现在 **113 个已跟踪文件**（含 README），而仓库是 PUBLIC、
`/admin/` 公网可达 → 任何能上网的人都能以超管身份登录。删一次不够：只要还有人把口令
写回测试/文档/脚本，泄漏就会复发。所以把"仓库里不许出现已泄露的口令"变成门禁。

## 判据（全部针对**已跟踪文件**，不看历史提交）
1. 已确认泄露的口令/令牌不得再出现在工作树里（明文只存 hex，仓库本身不再携带它）；
2. `.env` / `*.pem` / `id_rsa*` 这类运行期机密不得被跟踪；
3. 任何跟踪文件不得包含 PEM 私钥块；
4. `backend/config.py` 的 `SEED_ADMIN_PASSWORD` 不得有非空默认值（口令只能来自环境变量）。

历史提交里的旧口令无法靠改文件消除——**必须轮换生产口令 + 仓库转私有**（见交接卡
§上线纪律）。本检查器保证"新提交不再把口令带回来"。

用法：
    python scripts/check_secret_leaks.py            # 门禁
    python scripts/check_secret_leaks.py --self-test
退出码：0=OK / 1=发现泄漏 / 2=用法或环境错误。
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

#: 已确认泄露过的口令（**只存 hex**，避免检查器自己成为泄漏源）。
#: 新增条目只在"确认已公开泄露且已完成轮换"后添加。
_LEAKED_HEX = [
    "646d6b776f726473313233",  # 2026-12-06 终审：公开仓库 113 文件的旧后台口令
]

#: 运行期机密文件：名字像配置的也算（`.env` 任何后缀都不许跟踪）
_SECRET_NAMES = {".env", "id_rsa", "id_ed25519", "id_ecdsa"}
_SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx")
#: 拆成两段拼接：检查器**自己**也会被扫描，写完整字面量会自我误报
_PRIVATE_KEY_MARKERS = (
    "-----BEGIN " + "RSA PRIVATE KEY-----",
    "-----BEGIN " + "PRIVATE KEY-----",
)


def leaked_tokens() -> list[bytes]:
    return [bytes.fromhex(h) for h in _LEAKED_HEX]


def _tracked_files() -> list[str]:
    raw = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=False
    ).stdout.decode("utf-8", errors="replace")
    return [p for p in raw.split("\0") if p]


def scan_text(name: str, text: str, tokens: list[bytes]) -> list[str]:
    """单个文件的判据（纯函数，便于自检注入样本）。"""
    problems: list[str] = []
    base = pathlib.PurePosixPath(name).name
    lower = base.lower()
    if base in _SECRET_NAMES or lower.endswith(_SECRET_SUFFIXES):
        problems.append(f"{name}: 运行期机密文件被跟踪（必须进 .gitignore）")
    for marker in _PRIVATE_KEY_MARKERS:
        if marker in text:
            problems.append(
                f"{name}: 含 PEM 私钥块（第 {text[: text.index(marker)].count(chr(10)) + 1} 行）"
            )
    body = text.encode("utf-8", errors="replace")
    for token in tokens:
        if token in body:
            line = body[: body.index(token)].count(b"\n") + 1
            problems.append(f"{name}:{line}: 含已泄露口令/令牌（必须轮换并改为环境变量注入）")
    return problems


def scan_config_defaults() -> list[str]:
    """`SEED_ADMIN_PASSWORD` 不许有非空默认值（口令只能来自 env）。"""
    path = ROOT / "backend" / "config.py"
    if not path.exists():
        return [f"{path.relative_to(ROOT)}: 文件不存在（检查器失效）"]
    text = path.read_text(encoding="utf-8")
    for line in text.splitlines():
        if line.strip().startswith("SEED_ADMIN_PASSWORD") and '"' in line:
            default = line.split(":", 1)[1].strip()
            if default not in ('str = ""', "str = ''"):
                return [
                    f"backend/config.py: SEED_ADMIN_PASSWORD 默认值非空（{default}）"
                    "——口令只能来自环境变量"
                ]
    return []


def _self_test() -> int:
    problems: list[str] = []
    tokens = [b"s3cret-leak"]
    expect = [
        ("README.md", "口令 s3cret-leak", True),
        ("tests/x.py", "无泄漏", False),
        (".env", "DB_PASSWORD=x", True),
        ("deploy/key.pem", "x", True),
        ("x.txt", "-----BEGIN " + "PRIVATE KEY-----\nabc", True),
    ]
    for name, text, should_hit in expect:
        got = bool(scan_text(name, text, tokens))
        if got != should_hit:
            problems.append(f"注入样本 {name!r}: 期望 {'命中' if should_hit else '放行'}，实际相反")
    if problems:
        print("✗ S1 注入自检失败：")
        for p in problems:
            print(f"   {p}")
        return 1
    print("✓ S1 注入自检通过（口令/机密文件/私钥/干净样本 四类）")
    return 0


def main(argv: list[str]) -> int:
    if "--self-test" in argv:
        return _self_test()
    tokens = leaked_tokens()
    files = _tracked_files()
    if not files:
        print("✗ 取不到已跟踪文件（不在 git 仓库里？）")
        return 2
    problems: list[str] = []
    for rel in files:
        path = ROOT / rel
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
            continue
        problems.extend(scan_text(rel, text, tokens))
    problems.extend(scan_config_defaults())
    if problems:
        print(f"✗ 发现 {len(problems)} 处机密泄漏风险：")
        for p in problems[:40]:
            print(f"   {p}")
        if len(problems) > 40:
            print(f"   …还有 {len(problems) - 40} 处")
        print("\n处置：口令改环境变量注入并**轮换已泄露口令**；机密文件进 .gitignore。")
        return 1
    print(f"✓ 机密泄漏检查通过（{len(files)} 个跟踪文件，0 处命中）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
