// 全站统一的主标签页（批 276）
//
// 为什么有这一层：各页面原先各自 `<Tabs>`，样式只靠 antd 默认（企业风下就是"一行小字 + 下划线"），
// 看起来不像选项卡。现在统一为 **card 型页签**（矩形页签 + 描边 + 选中白底），
// 全站一个入口；子级筛选用 `FilterChips`（圆角胶囊），两者形状明显不同。
//
// 尺寸/颜色走主题 token（`src/theme`），换主题不需要改这里。
import { Tabs } from "antd";
import type { TabsProps } from "antd";

export default function PageTabs({ className, ...props }: TabsProps) {
  return (
    <Tabs
      type="card"
      size="middle"
      {...props}
      className={["page-tabs", className].filter(Boolean).join(" ")}
    />
  );
}
