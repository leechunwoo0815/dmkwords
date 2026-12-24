// admin-web/src/pages/book/MediaImportModal.tsx — 封面/音频批量导入（批 272）
//
// 为什么独立：BookManage 已超 800 行红线；本组件集中上传进度、轮询、心跳/卡死提示、
// 取消、逐条结果与 CSV 导出，父页只负责打开/关闭与完成后刷新列表。
import { Alert, App as AntdApp, Button, Modal, Progress, Select, Space, Tag, Typography, Upload } from "antd";
import { useEffect, useRef, useState } from "react";

import {
  apiCancelBookMediaImport,
  apiGetBookMediaImport,
  apiGetLatestBookMediaImport,
  apiStartBookMediaImport,
  type BookMediaImportJob,
} from "../../api/catalog";
import {
  isActiveMediaImport,
  isTerminalMediaImport,
  mediaImportElapsedSeconds,
  mediaImportHeartbeatAgeSeconds,
  shouldRestoreMediaImport,
} from "./mediaImportState";

const STATUS_TEXT: Record<string, string> = {
  queued: "排队中",
  running: "处理中",
  done: "已完成",
  failed: "整体失败",
  cancelled: "已取消",
};

type ResultRow = { isbn: string; status: string; reason: string };

export function MediaImportModal({
  open,
  onClose,
  onDone,
}: {
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}) {
  const { message } = AntdApp.useApp();
  const [file, setFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadPercent, setUploadPercent] = useState(0);
  const [job, setJob] = useState<BookMediaImportJob | null>(null);
  const [pollError, setPollError] = useState("");
  const [filter, setFilter] = useState<"all" | "succeeded" | "failed" | "skipped">("all");
  const pollRef = useRef<number | null>(null);
  const openRef = useRef(open);

  const stopPolling = () => {
    if (pollRef.current) window.clearInterval(pollRef.current);
    pollRef.current = null;
  };

  const startPolling = (jobId: number) => {
    stopPolling();
    setPollError("");
    pollRef.current = window.setInterval(async () => {
      try {
        const latest = await apiGetBookMediaImport(jobId);
        if (!openRef.current) return;
        setPollError("");
        setJob(latest);
        if (isTerminalMediaImport(latest.status)) {
          stopPolling();
          if (latest.status !== "failed") onDone();
        }
      } catch {
        // 轮询失败不等于任务失败：任务在后台继续
        if (openRef.current) setPollError("进度连接中断，正在重试…");
      }
    }, 1500);
  };

  useEffect(() => {
    openRef.current = open;
    if (!open) {
      stopPolling();
      return;
    }
    let alive = true;
    stopPolling();
    // 批 310：一次弹窗会话 = 一次任务。先彻底清掉上次界面，再只恢复仍在跑的任务；
    // 已完成/失败/已取消的旧任务不再回显（前端不后台轮询，任务线程本身已结束）。
    setFile(null);
    setUploading(false);
    setUploadPercent(0);
    setJob(null);
    setFilter("all");
    setPollError("");
    apiGetLatestBookMediaImport()
      .then((latest) => {
        if (!alive || !shouldRestoreMediaImport(latest) || !latest) return;
        setJob(latest);
        startPolling(latest.id);
      })
      .catch(() => {
        /* 无历史任务或接口失败都不阻断新上传 */
      });
    return () => {
      alive = false;
      stopPolling();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const start = async () => {
    if (!file) {
      message.warning("请选择 zip 文件");
      return;
    }
    if (uploading || running) return;
    const chosen = file;
    setUploading(true);
    setUploadPercent(0);
    // 上传新包时先把上次已完成的结果清掉，避免旧结果/旧计时占着界面
    setJob(null);
    try {
      const created = await apiStartBookMediaImport(chosen, setUploadPercent);
      // 上传成功即清空已选文件：完成后「开始导入」必须禁用，直到重新选下一个 zip
      setFile(null);
      if (openRef.current) {
        setJob(created);
        startPolling(created.id);
      }
    } catch (e) {
      message.error(e instanceof Error ? e.message : "上传失败");
    } finally {
      setUploading(false);
    }
  };

  const cancel = async () => {
    if (!job) return;
    try {
      await apiCancelBookMediaImport(job.id);
      message.success("已请求取消：当前这本处理完后停止");
      setJob(await apiGetBookMediaImport(job.id));
    } catch (e) {
      message.error(e instanceof Error ? e.message : "取消失败");
    }
  };

  const exportCsv = () => {
    if (!job) return;
    const rows = (job.results as ResultRow[]).filter(
      (r) => filter === "all" || r.status === filter
    );
    // 批 283（七维 P2 输入安全）：CSV 公式注入——以 = + - @ 或制表/回车开头的单元格在 Excel
    // 里会被当公式执行。统一加前导单引号并整体加引号（ISBN/状态也走同一函数，防以后加列漏掉）。
    const cell = (v: string) => {
      const text = v ?? "";
      const guarded = /^[=+\-@\t\r]/.test(text) ? `'${text}` : text;
      return `"${guarded.replace(/"/g, '""')}"`;
    };
    const csv = [
      "ISBN,结果,说明",
      ...rows.map((r) => [cell(r.isbn), cell(r.status), cell(r.reason || "")].join(",")),
    ].join("\n");
    const blob = new Blob(["\ufeff" + csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `media-import-${job.id}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const running = isActiveMediaImport(job?.status);
  const percent = job?.total ? Math.round((job.processed * 100) / job.total) : 0;
  const now = Date.now();
  const elapsed = mediaImportElapsedSeconds(job, now);
  const heartbeatAge = mediaImportHeartbeatAgeSeconds(job, now);
  const stalled = running && heartbeatAge !== null && heartbeatAge > 120;
  const eta =
    running && job && job.processed > 0 && job.total > job.processed
      ? Math.round((elapsed / job.processed) * (job.total - job.processed))
      : null;
  const rows = (job?.results ?? []) as ResultRow[];
  const visible = rows.filter((r) => filter === "all" || r.status === filter);

  return (
    <Modal
      title="批量导入封面/音频"
      open={open}
      width={680}
      onCancel={onClose}
      footer={[
        <Button key="close" onClick={onClose}>
          关闭
        </Button>,
        <Button
          key="start"
          type="primary"
          loading={uploading}
          disabled={!file || uploading || running}
          onClick={() => void start()}
        >
          开始导入
        </Button>,
      ]}
    >
      <Typography.Paragraph>
        把每个 ISBN 建一个文件夹（文件夹名 = ISBN），封面与音频放进去，再把这些文件夹打成一个{" "}
        <Typography.Text code>.zip</Typography.Text> 上传。支持 cover.jpg/png/webp 与
        audio.mp3/m4a/wav，单次建议不超过 200 本。
      </Typography.Paragraph>
      {!running && !uploading && (
        <Upload.Dragger
          accept=".zip"
          maxCount={1}
          beforeUpload={(f) => {
            setFile(f);
            return false;
          }}
          onRemove={() => setFile(null)}
        >
          <p className="ant-upload-text">点击或拖拽 zip 到这里</p>
          <p className="ant-upload-hint">只支持 .zip；rar 请先转成 zip</p>
        </Upload.Dragger>
      )}
      {uploading && (
        <div style={{ marginTop: 12 }}>
          <Progress percent={uploadPercent} status="active" />
          <Typography.Text type="secondary">
            正在上传 zip（{uploadPercent}%）…大文件请保持页面打开
          </Typography.Text>
        </div>
      )}
      {job && (
        <div style={{ marginTop: 16 }}>
          <Space align="center" wrap>
            <Tag
              color={
                job.status === "failed"
                  ? "red"
                  : job.status === "done"
                    ? "green"
                    : job.status === "cancelled"
                      ? "default"
                      : "processing"
              }
            >
              {STATUS_TEXT[job.status] ?? job.status}
            </Tag>
            <Typography.Text>
              共 {job.total} 本 · 成功 {job.succeeded} · 失败 {job.failed} · 跳过 {job.skipped}
            </Typography.Text>
            {running && job.current_isbn && (
              <Typography.Text type="secondary">正在处理 {job.current_isbn}</Typography.Text>
            )}
          </Space>
          <Progress
            percent={percent}
            status={stalled || job.status === "failed" ? "exception" : job.status === "done" ? "success" : "active"}
          />
          <Typography.Text type="secondary">
            已用 {elapsed}s
            {eta !== null ? ` · 预计剩余约 ${eta}s` : ""}
            {heartbeatAge !== null ? ` · 最近心跳 ${heartbeatAge}s 前` : ""}
          </Typography.Text>
          {stalled && (
            <Alert
              type="warning"
              showIcon
              style={{ marginTop: 8 }}
              message="超过 2 分钟没有心跳"
              description="可能卡在单个音频转码或磁盘 IO。任务仍在后台，可继续等待；如确认卡住可点「取消任务」，已处理的书不回滚。"
            />
          )}
          {pollError && (
            <Alert
              type="info"
              showIcon
              style={{ marginTop: 8 }}
              message={pollError}
              description="任务在后台继续；网络恢复后进度会自动追上。"
            />
          )}
          {job.error && (
            <Typography.Paragraph type="danger" style={{ marginTop: 8 }}>
              {job.error}
            </Typography.Paragraph>
          )}
          <Space style={{ marginTop: 8 }} wrap>
            <Select
              size="small"
              style={{ width: 130 }}
              value={filter}
              onChange={(v) => setFilter(v)}
              options={[
                { value: "all", label: `全部（${rows.length}）` },
                { value: "succeeded", label: `成功（${job.succeeded}）` },
                { value: "failed", label: `失败（${job.failed}）` },
                { value: "skipped", label: `跳过（${job.skipped}）` },
              ]}
            />
            <Button size="small" onClick={exportCsv}>
              导出结果 CSV
            </Button>
            {running && (
              <Button size="small" danger onClick={() => void cancel()}>
                取消任务
              </Button>
            )}
          </Space>
          <div style={{ maxHeight: 220, overflow: "auto", marginTop: 8 }}>
            {visible.slice(0, 200).map((r, i) => (
              <div
                key={`${r.isbn}-${i}`}
                style={{
                  fontSize: 12,
                  color:
                    r.status === "failed"
                      ? "var(--color-danger)"
                      : r.status === "skipped"
                        ? "var(--color-text-secondary)"
                        : "var(--color-success, #389e0d)",
                }}
              >
                {r.isbn}：{r.status === "succeeded" ? "成功" : r.status} · {r.reason}
              </div>
            ))}
            {visible.length > 200 && (
              <Typography.Text type="secondary">仅显示前 200 条，完整结果请导出 CSV</Typography.Text>
            )}
          </div>
        </div>
      )}
    </Modal>
  );
}
