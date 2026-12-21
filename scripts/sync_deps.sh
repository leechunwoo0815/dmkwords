#!/usr/bin/env bash
# ============================================================
# 同步 Python 依赖到服务器 .venv（部署第 2c 步）
#
# 为什么需要（2026-12-08 审计 P1-11）：deploy.sh 原先只 rsync backend/alembic，
# 不同步 pyproject.toml/uv.lock，也没有安装步骤——新增/升级依赖后代码上了、包没上，
# 运行期 ImportError 或功能静默降级。
#
# 为什么不用 `uv sync --frozen`（docs/25 实测）：服务器在境内，uv sync 只认 uv.lock 里的
# files.pythonhosted.org，`UV_INDEX_URL` 覆盖不了；官方做法是
# `uv export --format requirements-txt --no-hashes` + `uv pip install --index-url 镜像`。
#
# 用法（在 $DMK_ROOT 执行）：
#   bash scripts/sync_deps.sh
#   UV_BIN=/path/to/uv UV_INDEX_URL=https://... bash scripts/sync_deps.sh
#   DMK_SKIP_DEPS=1（由 deploy.sh 传入）→ 显式跳过（仅在确认本批无依赖变化时）
# ============================================================

set -Eeuo pipefail

cd "$(dirname "$0")/.."

if [ "${DMK_SKIP_DEPS:-0}" = "1" ]; then
  echo "⚠ DMK_SKIP_DEPS=1：跳过 Python 依赖同步（人工确认本批无依赖变化）"
  exit 0
fi

UV_BIN="${UV_BIN:-}"
if [ -z "$UV_BIN" ]; then
  UV_BIN="$(command -v uv 2>/dev/null || true)"
fi
if [ -z "$UV_BIN" ] && [ -x "$HOME/.local/bin/uv" ]; then
  UV_BIN="$HOME/.local/bin/uv"
fi
if [ -z "$UV_BIN" ] || [ ! -x "$UV_BIN" ]; then
  echo "✗ 未找到 uv（试过 PATH 与 \$HOME/.local/bin/uv）：无法同步依赖。" >&2
  echo "  处理：安装 uv，或用 UV_BIN=/path/to/uv 指定；确认本批无依赖变化可加 DMK_SKIP_DEPS=1。" >&2
  exit 1
fi

[ -f uv.lock ] || { echo "✗ 缺少 uv.lock：无法冻结依赖" >&2; exit 1; }
[ -x .venv/bin/python ] || { echo "✗ 缺少 .venv/bin/python：服务器虚拟环境未初始化" >&2; exit 1; }

TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT
"$UV_BIN" export --format requirements-txt --no-hashes --no-dev -o "$TMP"

# 批 301（2026-12-21 生产晒成就 500 热修）：CentOS 7 / glibc 2.17 上没有 Pillow 13 的
# manylinux2014 wheel，uv 会回退源码编译并链到系统 FreeType 2.8（缺 FT_Done_MM_Var）——
# import PIL.Image 正常、首次字体渲染（卡片/报告/海报）才 ImportError 500。锁文件保留
# Pillow 13（CVE 修复）给现代环境；glibc < 2.27 的旧主机改用约束里的 12.0.0 wheel（自带 FreeType）。
CONSTRAINT_ARGS=()
if command -v getconf >/dev/null 2>&1; then
  GLIBC_VER="$(getconf GNU_LIBC_VERSION 2>/dev/null || true)" # 形如 "glibc 2.17"
  GLIBC_NUM="${GLIBC_VER#glibc }"
  if [ -n "$GLIBC_NUM" ] && [ "$GLIBC_NUM" != "$GLIBC_VER" ]; then
    GLIBC_MAJOR="${GLIBC_NUM%%.*}"
    GLIBC_REST="${GLIBC_NUM#*.}"
    GLIBC_MINOR="${GLIBC_REST%%.*}"
    if { [ "$GLIBC_MAJOR" -lt 2 ] 2>/dev/null; } || \
       { [ "$GLIBC_MAJOR" -eq 2 ] 2>/dev/null && [ "$GLIBC_MINOR" -lt 27 ] 2>/dev/null; }; then
      if [ ! -f scripts/constraints-centos7.txt ]; then
        echo "✗ glibc ${GLIBC_NUM} (<2.27) 需要 scripts/constraints-centos7.txt（Pillow/Freetype 兼容）" >&2
        exit 1
      fi
      CONSTRAINT_ARGS=(--overrides scripts/constraints-centos7.txt --only-binary pillow)
      echo "⚠ glibc ${GLIBC_NUM} (<2.27)：按 scripts/constraints-centos7.txt 覆盖 Pillow（自带 FreeType 的 wheel）"
    fi
  fi
fi
# 批 301 自审：空数组在 bash 4.2 + set -u 下直接 "${arr[@]}" 会 unbound variable
# （CentOS 7 bash 4.2 / macOS bash 3.2 实测），用安全展开兼容无覆盖参数的环境。
"$UV_BIN" pip install --python .venv/bin/python -r "$TMP" \
  ${CONSTRAINT_ARGS[@]+"${CONSTRAINT_ARGS[@]}"} \
  --index-url "${UV_INDEX_URL:-https://mirrors.cloud.tencent.com/pypi/simple}"
echo "✓ Python 依赖已与 uv.lock 同步（$(wc -l < "$TMP") 条）"
