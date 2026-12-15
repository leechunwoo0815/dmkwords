// admin-web/src/hooks/useDifficultyOptions.ts — 难度档位清单（AR 8 档 / 蓝思 13 档 / 主题 8 / 阶段 6）
//
// 为什么做成 hook：列表新增弹窗、图书详情编辑弹窗都要这四组选项。唯一来源是后端
// `GET /api/admin/books/difficulty-options`（`book_filters.options_payload`），前端**不许**
// 再抄一份常量——`GRADE_OPTIONS` 那种前后端各写一遍的历史形态就是漂移源。
import { useEffect, useState } from "react";

import { apiGetDifficultyOptions, type DifficultyOptions } from "../api/catalog";

export function useDifficultyOptions() {
  const [options, setOptions] = useState<DifficultyOptions | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    apiGetDifficultyOptions()
      .then((data) => {
        if (alive) setOptions(data);
      })
      .catch(() => {
        if (alive) setFailed(true);
      });
    return () => {
      alive = false;
    };
  }, []);

  return { options, failed };
}
