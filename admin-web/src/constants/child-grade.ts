// 孩子年级选项（第一百九十五批，甲方 2026-11-30 定稿：上海五四制）
//
// 注意与 `constants/grade.ts` 区分：那个是**图书适读阶段**（3-4岁/5-6岁…，与 catalog 常量同源）；
// 本文件是**孩子的在读年级**。两者语义不同，不能合并。
//
// 上海小学 5 年、初中 4 年，六年级称「预备班」；幼儿园小/中/大班覆盖 3–6 岁。
// 合计 12 项（预备班标签写明"六年级"），覆盖 3–15 岁。**不含"学前班"**：那不是上海的标准建制。
// 后端 `children.grade` 是自由字符串且无业务逻辑依赖，所以这里只是"录入时的候选值"，
// 存量旧值不强制清洗——`gradeOptionsWith()` 会把旧值原样带进下拉并标注「旧值」。

export interface ChildGradeOption {
  value: string;
  label: string;
}

export const CHILD_GRADE_OPTIONS: ChildGradeOption[] = [
  { value: "幼儿园小班", label: "幼儿园小班" },
  { value: "幼儿园中班", label: "幼儿园中班" },
  { value: "幼儿园大班", label: "幼儿园大班" },
  { value: "一年级", label: "小学一年级" },
  { value: "二年级", label: "小学二年级" },
  { value: "三年级", label: "小学三年级" },
  { value: "四年级", label: "小学四年级" },
  { value: "五年级", label: "小学五年级" },
  { value: "预备班", label: "预备班（六年级）" },
  { value: "初一", label: "初一" },
  { value: "初二", label: "初二" },
  { value: "初三", label: "初三" },
];

const CHILD_GRADE_VALUES = new Set(CHILD_GRADE_OPTIONS.map((o) => o.value));

/** 下拉选项 = 标准项 + （可选）该孩子已有的旧值。旧值不静默丢弃，也不阻止保存。 */
export function childGradeOptionsWith(legacy?: string | null): ChildGradeOption[] {
  if (!legacy || CHILD_GRADE_VALUES.has(legacy)) return CHILD_GRADE_OPTIONS;
  return [...CHILD_GRADE_OPTIONS, { value: legacy, label: `${legacy}（旧值）` }];
}
