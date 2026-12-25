// pages/activity/ActivityDetailBlocksView.tsx — 管理端只读活动详情里的图文详情（批 314）
//
// 为什么单独抽组件：ActivityManage.tsx 已 763 行（800 红线）；且只读渲染与编辑器的
// 交互无关——这里只按顺序展示段落/配图/图注，配图走管理端带 token 的媒体 URL。
import { Typography } from "antd";

import { activityDetailImageUrl } from "../../api/activities";
import PreviewImage from "../../components/PreviewImage";
import {
  visibleActivityDetailBlocks,
  type ActivityDetailBlockInput,
} from "../../utils/activityDetailBlocks";

export default function ActivityDetailBlocksView({
  activityId,
  blocks,
}: {
  activityId: number;
  blocks: readonly ActivityDetailBlockInput[] | null | undefined;
}) {
  const items = visibleActivityDetailBlocks(blocks);
  if (!items.length) {
    return <Typography.Text type="secondary">暂无图文详情</Typography.Text>;
  }
  return (
    <div className="activity-detail-blocks">
      {items.map((item, index) => (
        item.kind === "paragraph" ? (
          <Typography.Paragraph
            key={`p-${index}`}
            style={{ whiteSpace: "pre-wrap", marginBottom: 4 }}
          >
            {item.text}
          </Typography.Paragraph>
        ) : (
          <figure key={`img-${index}`} className="activity-detail-block-figure">
            <PreviewImage
              src={activityDetailImageUrl(activityId, item.name)}
              alt={item.caption || "活动配图"}
              width="100%"
              height={200}
              fit="contain"
              radius={8}
            />
            {item.caption ? (
              <figcaption className="activity-detail-block-caption">{item.caption}</figcaption>
            ) : null}
          </figure>
        )
      ))}
    </div>
  );
}
