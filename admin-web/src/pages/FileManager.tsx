import { useCallback, useEffect, useMemo, useState } from "react";
import {
  App as AntdApp,
  Button,
  Card,
  Col,
  Descriptions,
  Input,
  Modal,
  Popconfirm,
  Row,
  Select,
  Space,
  Statistic,
  Table,
  Tag,
  Typography,
} from "antd";
import PageTabs from "../components/PageTabs";
import {
  DeleteOutlined,
  DownloadOutlined,
  EyeOutlined,
  ReloadOutlined,
  RollbackOutlined,
} from "@ant-design/icons";

import PageHead from "../components/PageHead";
import PaintEmpty from "../components/PaintEmpty";
import {
  apiMediaAdminFileUrl,
  apiMediaFiles,
  apiMediaRestore,
  apiMediaStorage,
  apiMediaTmpClean,
  apiMediaTrash,
  type MediaFileItem,
  type MediaFileList,
  type MediaStorage,
} from "../api/admin";
import { hasPermission, useAuth } from "../auth";

const CATEGORY_OPTIONS = [
  { value: "book_cover", label: "书目封面" },
  { value: "activity_cover", label: "活动封面" },
  { value: "book_audio", label: "书目音频" },
  { value: "activity_detail", label: "活动图文配图" },
  { value: "voucher", label: "收款凭证（只读）" },
  { value: "observation", label: "评估报告图" },
  { value: "circle", label: "阅读圈卡片" },
  { value: "report", label: "周报 / 月报" },
  { value: "trash", label: "回收站" },
];

function fmtBytes(bytes: number): string {
  if (!bytes) return "0";
  if (bytes >= 1073741824) return `${(bytes / 1073741824).toFixed(2)} GB`;
  if (bytes >= 1048576) return `${(bytes / 1048576).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${bytes} B`;
}

function fmtMtime(value: string): string {
  return value || "—";
}

export default function FileManager() {
  const { message } = AntdApp.useApp();
  const { permissions } = useAuth();
  const isSuper = hasPermission(permissions, "audit.view");

  const [storage, setStorage] = useState<MediaStorage | null>(null);
  const [storageError, setStorageError] = useState("");
  const [storageLoading, setStorageLoading] = useState(false);

  const [category, setCategory] = useState("book_cover");
  const [status, setStatus] = useState("");
  const [keyword, setKeyword] = useState("");
  const [page, setPage] = useState(1);
  const [list, setList] = useState<MediaFileList | null>(null);
  const [listError, setListError] = useState("");
  const [listLoading, setListLoading] = useState(false);

  const [preview, setPreview] = useState<MediaFileItem | null>(null);
  const [trashTarget, setTrashTarget] = useState<MediaFileItem | null>(null);
  const [trashReason, setTrashReason] = useState("");
  const [busy, setBusy] = useState(false);

  const loadStorage = useCallback(async () => {
    setStorageLoading(true);
    try {
      setStorage(await apiMediaStorage());
      setStorageError("");
    } catch (e) {
      setStorageError((e as Error).message || "文件总览加载失败");
    } finally {
      setStorageLoading(false);
    }
  }, []);

  const loadFiles = useCallback(async () => {
    setListLoading(true);
    try {
      setList(await apiMediaFiles({ category, status, keyword, page, page_size: 50 }));
      setListError("");
    } catch (e) {
      setListError((e as Error).message || "文件列表加载失败");
    } finally {
      setListLoading(false);
    }
  }, [category, status, keyword, page]);

  useEffect(() => {
    void loadStorage();
  }, [loadStorage]);

  useEffect(() => {
    void loadFiles();
  }, [loadFiles]);

  const backupTotal = useMemo(() => {
    if (!storage) return 0;
    const dirs = storage.backups.dirs.reduce((sum, d) => sum + d.bytes, 0);
    const dumps = storage.backups.full_dumps.reduce((sum, d) => sum + d.bytes, 0);
    const releases = storage.backups.releases.reduce((sum, d) => sum + d.bytes, 0);
    return dirs + dumps + releases;
  }, [storage]);

  const onTrash = async () => {
    if (!trashTarget) return;
    const reason = trashReason.trim();
    if (!reason) {
      message.warning("请填写清理原因（审计留痕）");
      return;
    }
    setBusy(true);
    try {
      await apiMediaTrash(reason, false, [trashTarget.rel_path]);
      message.success("已移入回收站（可还原）");
      setTrashTarget(null);
      setTrashReason("");
      await Promise.all([loadStorage(), loadFiles()]);
    } catch (e) {
      message.error((e as Error).message || "移入回收站失败");
    } finally {
      setBusy(false);
    }
  };

  const onRestore = async (row: MediaFileItem) => {
    if (!row.trash_entry_id) return;
    setBusy(true);
    try {
      await apiMediaRestore(row.trash_entry_id);
      message.success("已还原");
      await Promise.all([loadStorage(), loadFiles()]);
    } catch (e) {
      message.error((e as Error).message || "还原失败");
    } finally {
      setBusy(false);
    }
  };

  const onCleanTmp = async () => {
    setBusy(true);
    try {
      const res = await apiMediaTmpClean();
      message.success(`已清理 ${res.removed} 个临时文件（${fmtBytes(res.bytes)}）`);
      await loadStorage();
    } catch (e) {
      message.error((e as Error).message || "清理失败");
    } finally {
      setBusy(false);
    }
  };

  const columns = [
    {
      title: "文件",
      dataIndex: "name",
      width: 420,
      render: (_: string, row: MediaFileItem) => (
        <div style={{ display: "flex", flexDirection: "column", gap: 2, minWidth: 0 }}>
          <Typography.Text strong ellipsis={{ tooltip: row.name }}>
            {row.name}
          </Typography.Text>
          <Typography.Text type="secondary" style={{ fontSize: 12 }} ellipsis={{ tooltip: row.rel_path }}>
            {row.rel_path}
          </Typography.Text>
        </div>
      ),
    },
    {
      title: "分类",
      dataIndex: "category_label",
      width: 120,
      render: (label: string) => <Tag>{label}</Tag>,
    },
    {
      title: "谁在用",
      dataIndex: "owner",
      width: 180,
      render: (_: string, row: MediaFileItem) =>
        row.referenced ? (
          <span>
            {row.owner}
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              （{row.owner_kind}）
            </Typography.Text>
          </span>
        ) : (
          <Tag color="orange">未被引用</Tag>
        ),
    },
    {
      title: "大小",
      dataIndex: "bytes",
      width: 100,
      render: (bytes: number) => <span style={{ fontVariantNumeric: "tabular-nums" }}>{fmtBytes(bytes)}</span>,
    },
    { title: "修改时间", dataIndex: "mtime", width: 150, render: fmtMtime },
    {
      title: "操作",
      key: "actions",
      width: 220,
      render: (_: unknown, row: MediaFileItem) => (
        <Space size={4} wrap>
          {row.previewable && (
            <Button size="small" type="link" icon={<EyeOutlined />} onClick={() => setPreview(row)}>
              预览
            </Button>
          )}
          <Button
            size="small"
            type="link"
            icon={<DownloadOutlined />}
            href={apiMediaAdminFileUrl(row.rel_path, true)}
            target="_blank"
          >
            下载
          </Button>
          {row.category === "trash" && row.trash_entry_id && isSuper && (
            <Popconfirm title="还原到原位置？" onConfirm={() => onRestore(row)}>
              <Button size="small" type="link" icon={<RollbackOutlined />} disabled={busy}>
                还原
              </Button>
            </Popconfirm>
          )}
          {row.category !== "trash" && !row.referenced && isSuper && (
            <Button size="small" type="link" danger icon={<DeleteOutlined />} onClick={() => setTrashTarget(row)}>
              移入回收站
            </Button>
          )}
        </Space>
      ),
    },
  ];

  const systemTables = storage ? (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card size="small" title={`前端产物 dist（${fmtBytes(storage.dist.bytes)}）`}>
        <Table
          size="small"
          rowKey="name"
          pagination={false}
          dataSource={storage.dist.backups}
          columns={[
            { title: "历史备份", dataIndex: "name" },
            { title: "大小", dataIndex: "bytes", render: fmtBytes, width: 120 },
            { title: "时间", dataIndex: "mtime", width: 160, render: fmtMtime },
          ]}
          locale={{ emptyText: "没有历史 dist 备份" }}
        />
      </Card>
      <Card size="small" title={`备份目录（${fmtBytes(backupTotal)}）`}>
        <Descriptions size="small" column={1} bordered>
          {storage.backups.dirs.map((item) => (
            <Descriptions.Item key={item.name} label={item.name}>
              {fmtBytes(item.bytes)}
            </Descriptions.Item>
          ))}
        </Descriptions>
        <Table
          size="small"
          style={{ marginTop: 12 }}
          rowKey="name"
          pagination={false}
          dataSource={storage.backups.full_dumps}
          columns={[
            { title: "全量转储（最近 5 份）", dataIndex: "name" },
            { title: "大小", dataIndex: "bytes", render: fmtBytes, width: 120 },
            { title: "时间", dataIndex: "mtime", width: 160, render: fmtMtime },
          ]}
          locale={{ emptyText: "没有全量转储" }}
        />
        <Table
          size="small"
          style={{ marginTop: 12 }}
          rowKey="name"
          pagination={false}
          dataSource={storage.backups.releases}
          columns={[
            { title: "发布快照（回滚锚点）", dataIndex: "name" },
            { title: "大小", dataIndex: "bytes", render: fmtBytes, width: 120 },
            { title: "时间", dataIndex: "mtime", width: 160, render: fmtMtime },
          ]}
          locale={{ emptyText: "没有发布快照" }}
        />
      </Card>
      <Card size="small" title="词典库与日志（只读）">
        <Descriptions size="small" column={1} bordered>
          <Descriptions.Item label="词典库 data/ecdict.db">
            {fmtBytes(storage.dictionary.bytes)}
            <Typography.Text type="secondary" style={{ marginLeft: 8, fontSize: 12 }}>
              禁止删除
            </Typography.Text>
          </Descriptions.Item>
          <Descriptions.Item label="访问/错误日志">
            {storage.logs.readable
              ? `${storage.logs.files} 个文件 / ${fmtBytes(storage.logs.bytes)}`
              : "应用账号无读权限（只显示目录状态）"}
          </Descriptions.Item>
          <Descriptions.Item label="磁盘">
            已用 {fmtBytes(storage.disk.used)} / 共 {fmtBytes(storage.disk.total)}，剩余{" "}
            <Typography.Text strong>{fmtBytes(storage.disk.free)}</Typography.Text>
          </Descriptions.Item>
        </Descriptions>
      </Card>
    </Space>
  ) : null;

  return (
    <div>
      <PageHead
        title="文件管理"
        desc="服务器上所有业务媒体与系统文件的一张清单：谁在用、多大、能不能清。在用文件不在此删除（请到对应业务页处理）。"
        extra={
          <Space>
            <Button
              icon={<ReloadOutlined />}
              loading={storageLoading || listLoading}
              onClick={() => {
                void loadStorage();
                void loadFiles();
              }}
            >
              刷新
            </Button>
            {isSuper && (
              <Popconfirm
                title="清理超龄（60 分钟以上）的转码临时文件？"
                description="只删 uploads/.tmp-upload，不动任何业务文件。"
                onConfirm={onCleanTmp}
              >
                <Button icon={<DeleteOutlined />} disabled={busy}>
                  清理临时文件
                </Button>
              </Popconfirm>
            )}
          </Space>
        }
      />

      {storageError ? (
        <PaintEmpty message="文件总览加载失败" description={storageError} />
      ) : (
        <Row gutter={[12, 12]} style={{ marginBottom: 12 }}>
          <Col xs={12} md={4}>
            <Card size="small">
              <Statistic title="业务媒体" value={fmtBytes(storage?.uploads.bytes ?? 0)} suffix={`/ ${storage?.uploads.files ?? 0} 个`} />
            </Card>
          </Col>
          <Col xs={12} md={4}>
            <Card size="small">
              <Statistic title="回收站" value={fmtBytes(storage?.uploads.trash.bytes ?? 0)} suffix={`/ ${storage?.uploads.trash.files ?? 0} 个`} />
            </Card>
          </Col>
          <Col xs={12} md={4}>
            <Card size="small">
              <Statistic title="转码临时文件" value={fmtBytes(storage?.uploads.tmp.bytes ?? 0)} suffix={`/ ${storage?.uploads.tmp.files ?? 0} 个`} />
            </Card>
          </Col>
          <Col xs={12} md={4}>
            <Card size="small">
              <Statistic title="备份与快照" value={fmtBytes(backupTotal)} />
            </Card>
          </Col>
          <Col xs={12} md={4}>
            <Card size="small">
              <Statistic title="词典库" value={fmtBytes(storage?.dictionary.bytes ?? 0)} />
            </Card>
          </Col>
          <Col xs={12} md={4}>
            <Card size="small">
              <Statistic title="磁盘剩余" value={fmtBytes(storage?.disk.free ?? 0)} />
            </Card>
          </Col>
        </Row>
      )}

      <PageTabs
        items={[
          {
            key: "media",
            label: "业务媒体",
            children: (
              <Card size="small">
                <Space wrap style={{ marginBottom: 12 }}>
                  <Select
                    style={{ width: 190 }}
                    value={category}
                    options={CATEGORY_OPTIONS}
                    onChange={(value) => {
                      setCategory(value);
                      setPage(1);
                    }}
                  />
                  <Select
                    style={{ width: 150 }}
                    value={status}
                    options={[
                      { value: "", label: "全部状态" },
                      { value: "in_use", label: "在用" },
                      { value: "orphan", label: "未被引用" },
                    ]}
                    onChange={(value) => {
                      setStatus(value);
                      setPage(1);
                    }}
                  />
                  <Input.Search
                    allowClear
                    placeholder="搜文件名 / 路径 / 关联对象"
                    style={{ width: 280 }}
                    onSearch={(value) => {
                      setKeyword(value.trim());
                      setPage(1);
                    }}
                  />
                </Space>
                {listError ? (
                  <PaintEmpty message="文件列表加载失败" description={listError} />
                ) : (
                  <Table
                    size="small"
                    rowKey="rel_path"
                    loading={listLoading}
                    dataSource={list?.items ?? []}
                    columns={columns}
                    scroll={{ x: 1080 }}
                    pagination={{
                      current: page,
                      pageSize: 50,
                      total: list?.total ?? 0,
                      showSizeChanger: false,
                      onChange: setPage,
                      showTotal: (total) => `共 ${total} 个文件`,
                    }}
                    locale={{ emptyText: "该分类下没有文件" }}
                  />
                )}
              </Card>
            ),
          },
          {
            key: "system",
            label: "系统文件（只读）",
            children: systemTables ?? <PaintEmpty message="暂无数据" description="等待总览加载" />,
          },
        ]}
      />

      <Modal
        open={!!preview}
        title={preview?.rel_path}
        footer={null}
        width={720}
        onCancel={() => setPreview(null)}
      >
        {preview?.kind === "image" && (
          <img
            alt={preview.name}
            src={apiMediaAdminFileUrl(preview.rel_path)}
            style={{ maxWidth: "100%", maxHeight: "70vh", display: "block", margin: "0 auto" }}
          />
        )}
        {preview?.kind === "audio" && (
          <audio controls autoPlay src={apiMediaAdminFileUrl(preview.rel_path)} style={{ width: "100%" }} />
        )}
      </Modal>

      <Modal
        open={!!trashTarget}
        title="移入回收站"
        okText="确认移入"
        okButtonProps={{ danger: true, loading: busy, disabled: !trashReason.trim() }}
        onOk={onTrash}
        onCancel={() => {
          setTrashTarget(null);
          setTrashReason("");
        }}
      >
        <Typography.Paragraph type="secondary">
          {trashTarget?.rel_path}
          <br />
          只移动不物理删除，30 天内可还原；该文件当前未被任何业务引用。
        </Typography.Paragraph>
        <Input.TextArea
          rows={3}
          maxLength={200}
          showCount
          placeholder="清理原因（必填，审计留痕）"
          value={trashReason}
          onChange={(e) => setTrashReason(e.target.value)}
        />
      </Modal>
    </div>
  );
}
