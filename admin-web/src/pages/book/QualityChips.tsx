// 图书质量筛选胶囊（批 276）— 从 BookManage 抽出（该页已逼近 800 行）
//
// 语义：这些不是"状态分区"，而是"待处理项"筛选，所以用子级胶囊而不是主标签页。
import FilterChips from "../../components/FilterChips";

export const QUALITY_TABS = [
  "ar",
  "ar_irregular",
  "lexile_todo",
  "no_cover",
  "no_audio",
  "quiz_incomplete",
] as const;

export default function QualityChips({
  tab,
  counts,
  countsFailed,
  quizTarget,
  onChange,
}: {
  tab: string;
  counts: Record<string, number>;
  countsFailed: boolean;
  /** 「测验未满 N 道」里的 N（配置项 quiz_questions_per_book） */
  quizTarget: number;
  onChange: (key: string) => void;
}) {
  const n = (key: string) => (countsFailed ? null : (counts[key] ?? 0));
  return (
    <FilterChips
      className="book-quality-chips"
      label="快捷筛选："
      value={(QUALITY_TABS as readonly string[]).includes(tab) ? tab : "all"}
      onChange={(key) => onChange(key === tab || key === "all" ? "all" : key)}
      options={[
        { key: "all", label: "全部" },
        { key: "ar", label: "AR 待配置", count: n("ar") },
        { key: "ar_irregular", label: "AR 档位不规范", count: n("ar_irregular") },
        { key: "lexile_todo", label: "蓝思待处理", count: n("lexile_todo") },
        { key: "quiz_incomplete", label: `测验未满 ${quizTarget} 道`, count: n("quiz_incomplete") },
        { key: "no_cover", label: "未传封面", count: n("no_cover") },
        { key: "no_audio", label: "未传音频", count: n("no_audio") },
      ]}
    />
  );
}
