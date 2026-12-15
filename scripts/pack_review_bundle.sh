#!/usr/bin/env bash
# 打包外部专家复审材料（第两百批，2026-11-30）
#
# 用法：
#   bash scripts/pack_review_bundle.sh              # 产出 /tmp/dmkwords-外部复审包-<日期>/
#   bash scripts/pack_review_bundle.sh /path/out    # 指定输出目录
#
# 包含：任务书（人类版/模型版）+ 背景附录 + 生成物样图 + 源码快照 + 环境与数字清单。
# 不含：.env / 密钥 / 生产数据 / 数据库导出（本复审不需要，且不得外发）。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${1:-/tmp/dmkwords-外部复审包-$(date +%Y%m%d)}"
mkdir -p "$OUT"/{文档,源码,图片,数字}

echo "== 1/5 文档 =="
cp "$ROOT"/docs/外部专家复审-*.md "$OUT/文档/" 2>/dev/null || true
cp "$ROOT/docs/审查报告-专家复审-20261130.md" "$OUT/文档/"
cp "$ROOT/docs/04-模块交付顺序与手动验收手册.md" "$OUT/文档/"
cp "$ROOT/docs/项目交接-20260824.md" "$OUT/文档/"
cp "$ROOT/docs/LEDGER.md" "$OUT/文档/"
cp "$ROOT/CLAUDE.md" "$OUT/文档/项目宪法.md"
cp "$ROOT/error_list/错误记忆库-全项目-20260831.md" "$OUT/文档/"

echo "== 2/5 源码快照 =="
FILES=(
  backend/domain/reading_circle/art.py
  backend/domain/reading_circle/art_mascot.py
  backend/domain/reading_circle/art_avatar.py
  backend/domain/reading_circle/art_avatar_base.py
  backend/domain/reading_circle/art_avatar_ocean.py
  backend/domain/reading_circle/art_avatar_cosmos.py
  backend/domain/reading_circle/art_avatar_forest.py
  backend/domain/reading_circle/art_avatar_dessert.py
  backend/domain/reading_circle/card_render.py
  backend/domain/reading_circle/profile_service.py
  backend/domain/growth/report_service.py
  backend/domain/identity/service.py
  backend/common/file_storage.py
  backend/common/media_paths.py
  scripts/rebuild_circle_images.py
  scripts/card_render_env.json
  scripts/gen_wm15_visuals.py
  scripts/optimize_miniapp_icons.py
  tests/unit/test_card_render_determinism_20261130.py
  tests/unit/test_mascot_art_geometry_20261130.py
  tests/unit/test_avatar_library_20261130.py
  tests/unit/test_wm15_assets.py
  tests/unit/test_circle_image_selfheal_20261030.py
  admin-web/src/components/AvatarPicker.tsx
  miniapp/pages/member/member.js
  miniapp/pages/member/member.wxml
  miniapp/pages/member/member.wxss
  miniapp/utils/avatars.js
)
for f in "${FILES[@]}"; do
  mkdir -p "$OUT/源码/$(dirname "$f")"
  cp "$ROOT/$f" "$OUT/源码/$f"
done

echo "== 3/5 图片（32 枚头像 + 4 张卡片样图） =="
mkdir -p "$OUT/图片/头像256"
cp "$ROOT"/admin-web/public/avatars/{ocean,cosmos,forest,dessert}_*.png "$OUT/图片/头像256/" 2>/dev/null || true
cd "$ROOT" && python - <<'PY' "$OUT"
import json, os, sys
from backend.domain.reading_circle import card_render
out = os.path.join(sys.argv[1], "图片", "卡片样图")
os.makedirs(out, exist_ok=True)
samples = {
    "rank_top": {"card_type": "rank_top", "label": "周榜上榜", "title": "周榜上榜！",
                 "value_text": "第 2 名", "value_label": "11月23日 周榜 · 480 词",
                 "english_name": "小朋友003", "date": "2026-11-30"},
    "breakthrough": {"card_type": "breakthrough", "label": "单日突破", "title": "单日突破！",
                     "value_text": "85,000 词", "value_label": "2026-10-21 单日新高",
                     "english_name": "Demo", "date": "2026-11-30"},
    "weekly_report": {"card_type": "weekly_report", "label": "阅读周报", "title": "阅读周报",
                      "value_text": "120 词", "value_label": "读完 1 本",
                      "english_name": "小朋友003", "date": "2026-11-30"},
    "finish_book": {"card_type": "finish_book", "label": "读完一本书", "title": "读完啦！",
                    "value_text": "1 本", "value_label": "《The Mouse and the Motorcycle》",
                    "english_name": "小朋友001", "date": "2026-11-30"},
}
for name, data in samples.items():
    full, thumb = card_render.card_images(data)
    full.convert("RGB").save(os.path.join(out, f"{name}_full.jpg"), quality=88)
    thumb.convert("RGB").save(os.path.join(out, f"{name}_thumb.jpg"), quality=88)
print("卡片样图:", len(os.listdir(out)))
PY

echo "== 4/5 数字与日志 =="
cd "$ROOT"
{
  echo "# 环境与数字清单（生成于 $(date '+%F %T')）"
  echo
  echo "## git"
  git log --oneline -8
  echo
  echo "## 环境指纹（scripts/card_render_env.json）"
  cat scripts/card_render_env.json
  echo
  echo "## 测试清单条数"
  python -c "import json;print(json.load(open('tests/test_inventory.json'))['count'])"
  echo
  echo "## 小程序主包估算"
  python scripts/optimize_miniapp_icons.py | tail -4
} > "$OUT/数字/环境与数字.md" 2>&1

LATEST_GATE="$(ls -t gate-runs/*/*.log 2>/dev/null | head -1 || true)"
if [ -n "${LATEST_GATE:-}" ]; then
  tail -60 "$LATEST_GATE" > "$OUT/数字/门禁日志尾部.log"
fi

echo "== 5/5 说明 =="
cat > "$OUT/README.md" <<'MD'
# 外部专家复审材料包

| 目录 | 内容 | 对应任务书 |
|---|---|---|
| `文档/` | 任务书（人类版/模型版）、项目背景与不变量附录、上一轮内部复审报告、验收手册、交接卡、LEDGER、项目宪法、错误记忆库 | 附录 §3 不变量；人类版 §6 文档抽查 |
| `源码/` | 本次两批 + 当日修复涉及的全部源文件（保留目录结构） | 人类版 §2 / 模型版【材料】 |
| `图片/` | 32 枚头像（256px）、4 张卡片样图（大图 + 缩略图） | 视觉与形状判断 |
| `数字/` | git 近 8 次提交、环境指纹、测试条数、主包体积、最近一次门禁日志尾部 | 人类版 Step 1 基线 |

**不含**：`.env`、密钥、生产数据库导出、用户数据。复审不需要这些，且不得外发。

边界（请在复审中遵守）：**只读**——不改代码、不 push、不 `--apply`、不连生产；
结论要有证据；找不到问题的项也要写"已核 + 核验方式"。
MD

echo
echo "✅ 打包完成：$OUT"
du -sh "$OUT"
