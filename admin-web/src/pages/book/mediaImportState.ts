// 封面/音频批量导入弹窗的状态口径（批 310 增补）——纯函数，供组件与单测共用。
//
// 口径：
// - 打开弹窗仅恢复「排队中 / 处理中」的任务（允许关闭后再回来继续看进度）；
// - 已完成 / 失败 / 已取消的旧任务不再回显，弹窗回到全新上传界面；
// - 运行中按 now 计算已用时间/心跳；终态后已用时间冻结在 finished_at（回落 heartbeat/start），
//   且不再显示心跳（避免关闭后再打开看到「已用 556s · 最近心跳 …」一直增长）。

export const ACTIVE_IMPORT_STATUSES = ["queued", "running"] as const;
export const TERMINAL_IMPORT_STATUSES = ["done", "failed", "cancelled"] as const;

export interface ImportJobTimes {
  status?: string | null;
  started_at?: string | null;
  heartbeat_at?: string | null;
  finished_at?: string | null;
}

export function isActiveMediaImport(status?: string | null): boolean {
  return status === "queued" || status === "running";
}

export function isTerminalMediaImport(status?: string | null): boolean {
  return status === "done" || status === "failed" || status === "cancelled";
}

export function shouldRestoreMediaImport(job: ImportJobTimes | null | undefined): boolean {
  return Boolean(job && isActiveMediaImport(job.status));
}

function parseTime(value?: string | null): number | null {
  if (!value) return null;
  const ms = Date.parse(value);
  return Number.isFinite(ms) ? ms : null;
}

export function mediaImportElapsedSeconds(
  job: ImportJobTimes | null | undefined,
  nowMs: number = Date.now(),
): number {
  if (!job) return 0;
  const started = parseTime(job.started_at);
  if (started === null) return 0;
  const end = isTerminalMediaImport(job.status)
    ? (parseTime(job.finished_at) ?? parseTime(job.heartbeat_at) ?? started)
    : nowMs;
  return Math.max(0, Math.floor((end - started) / 1000));
}

export function mediaImportHeartbeatAgeSeconds(
  job: ImportJobTimes | null | undefined,
  nowMs: number = Date.now(),
): number | null {
  if (!job || isTerminalMediaImport(job.status)) return null;
  const heartbeat = parseTime(job.heartbeat_at);
  if (heartbeat === null) return null;
  return Math.max(0, Math.floor((nowMs - heartbeat) / 1000));
}
