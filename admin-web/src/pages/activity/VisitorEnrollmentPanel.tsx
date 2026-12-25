import { useCallback, useEffect, useMemo, useState } from "react";
import {
  App as AntdApp,
  Button,
  Input,
  Popconfirm,
  Space,
  Table,
  Tag,
  Typography,
} from "antd";
import {
  apiCancelVisitorEnrollment,
  apiListVisitorEnrollments,
  apiVisitorSignin,
  type VisitorEnrollmentItem,
} from "../../api/activities";

const STATUS_LABEL: Record<string, string> = {
  registered: "已登记",
  checked_in: "已签到",
  cancelled: "已取消",
};
const STATUS_COLOR: Record<string, string> = {
  registered: "orange",
  checked_in: "green",
  cancelled: "default",
};

function fmtTime(v: string | null): string {
  return v ? v.replace("T", " ").slice(0, 19) : "—";
}

/** 活动报名名单 · 访客报名区（批 317：手机号查询 + 店员点击签到/取消）。 */
export default function VisitorEnrollmentPanel({ activityId }: { activityId: number }) {
  const { message } = AntdApp.useApp();
  const [rows, setRows] = useState<VisitorEnrollmentItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [keyword, setKeyword] = useState("");
  const [actingId, setActingId] = useState<number | null>(null);

  const load = useCallback(() => {
    setLoading(true);
    setLoadError("");
    apiListVisitorEnrollments(activityId)
      .then((list) => setRows(list || []))
      .catch((e: Error) => setLoadError(e.message || "访客报名加载失败"))
      .finally(() => setLoading(false));
  }, [activityId]);

  useEffect(() => {
    setKeyword("");
    load();
  }, [activityId, load]);

  const filtered = useMemo(() => {
    const kw = keyword.trim();
    if (!kw) return rows;
    return rows.filter((r) => String(r.phone || "").includes(kw));
  }, [rows, keyword]);

  const checkedCount = rows.filter((r) => r.status === "checked_in").length;

  const onSignin = async (row: VisitorEnrollmentItem) => {
    if (actingId !== null) return;
    setActingId(row.id);
    try {
      await apiVisitorSignin(activityId, row.id);
      message.success(`已签到：${row.phone}`);
      load();
    } catch (e) {
      message.error((e as Error).message || "签到失败");
    } finally {
      setActingId(null);
    }
  };

  const onCancel = async (row: VisitorEnrollmentItem) => {
    if (actingId !== null) return;
    setActingId(row.id);
    try {
      await apiCancelVisitorEnrollment(activityId, row.id);
      message.success("已取消该访客登记，名额已释放");
      load();
    } catch (e) {
      message.error((e as Error).message || "取消登记失败");
    } finally {
      setActingId(null);
    }
  };

  return (
    <div style={{ marginTop: 20 }}>
      <Typography.Title level={5} style={{ fontFamily: "var(--font-heading)", marginBottom: 8 }}>
        访客报名（仅 99 元亲子活动）
      </Typography.Title>
      <Space wrap style={{ marginBottom: 10 }}>
        <Input
          allowClear
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          placeholder="输入手机号查询（完整或后四位）"
          style={{ width: 240 }}
        />
        <Typography.Text type="secondary">
          共 {rows.length} 人 · 已签到 {checkedCount} 人
        </Typography.Text>
      </Space>
      {loadError && (
        <Typography.Text type="warning" style={{ display: "block", marginBottom: 8 }}>
          访客报名加载失败：{loadError}
          <Typography.Link onClick={load} style={{ marginLeft: 8 }}>重试</Typography.Link>
        </Typography.Text>
      )}
      <Table<VisitorEnrollmentItem>
        rowKey="id"
        loading={loading}
        dataSource={filtered}
        size="small"
        pagination={false}
        locale={{ emptyText: loadError ? "—" : keyword.trim() ? "未查到匹配手机号" : "暂无访客报名" }}
        scroll={{ x: "max-content" }}
        columns={[
          { title: "手机号", dataIndex: "phone", width: 130 },
          {
            title: "状态",
            dataIndex: "status",
            width: 90,
            render: (s: string) => <Tag color={STATUS_COLOR[s]}>{STATUS_LABEL[s] ?? s}</Tag>,
          },
          { title: "报名时间", dataIndex: "created_at", width: 160, render: fmtTime },
          { title: "签到时间", dataIndex: "checked_in_at", width: 160, render: fmtTime },
          {
            title: "操作",
            width: 130,
            render: (_: unknown, row: VisitorEnrollmentItem) => {
              if (row.status !== "registered") return "—";
              return (
                <Space size={4}>
                  <Popconfirm
                    title="确认给该访客签到？"
                    description={row.phone}
                    onConfirm={() => onSignin(row)}
                  >
                    <Button size="small" type="primary" loading={actingId === row.id}>
                      签到
                    </Button>
                  </Popconfirm>
                  <Popconfirm
                    title="取消该访客登记？"
                    description="取消后释放名额（已签到不可取消）"
                    onConfirm={() => onCancel(row)}
                  >
                    <Button size="small" danger loading={actingId === row.id}>
                      取消
                    </Button>
                  </Popconfirm>
                </Space>
              );
            },
          },
        ]}
      />
    </div>
  );
}
