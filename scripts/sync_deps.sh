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
"$UV_BIN" pip install --python .venv/bin/python -r "$TMP" \
  --index-url "${UV_INDEX_URL:-https://mirrors.cloud.tencent.com/pypi/simple}"
echo "✓ Python 依赖已与 uv.lock 同步（$(wc -l < "$TMP") 条）"
