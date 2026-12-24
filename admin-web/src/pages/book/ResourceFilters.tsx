// 图书管理·资源正向筛选（批 310）：从 BookManage 抽出，避免逼近 800 行红线。
import { Checkbox, Space, Typography } from "antd";

export interface ResourceFilterValue {
  hasCover: boolean;
  hasAudio: boolean;
  hasQuiz: boolean;
}

export default function ResourceFilters({
  value,
  onChange,
}: {
  value: ResourceFilterValue;
  onChange: (next: ResourceFilterValue) => void;
}) {
  const set = (patch: Partial<ResourceFilterValue>) => onChange({ ...value, ...patch });
  return (
    <Space size={4}>
      <Typography.Text type="secondary" style={{ fontSize: 13 }}>
        资源筛选：
      </Typography.Text>
      <Checkbox
        checked={value.hasCover}
        onChange={(e) => set({ hasCover: e.target.checked })}
      >
        已传封面
      </Checkbox>
      <Checkbox
        checked={value.hasAudio}
        onChange={(e) => set({ hasAudio: e.target.checked })}
      >
        已传音频
      </Checkbox>
      <Checkbox
        checked={value.hasQuiz}
        onChange={(e) => set({ hasQuiz: e.target.checked })}
      >
        已有测验题
      </Checkbox>
    </Space>
  );
}
