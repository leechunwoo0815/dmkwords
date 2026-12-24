// catalog 域 API（类型由 openapi-typescript 生成）
import { handleAuthStatus, mediaAuthQuery, request } from "./client";
import type { components } from "./schema";

export type Book = components["schemas"]["BookResponse"];
export type BookCopy = components["schemas"]["CopyResponse"];
export type QuizQuestion = components["schemas"]["QuizQuestionResponse"];
/** AR 8 档 / 蓝思 13 档（**后端下发**，见 apiGetDifficultyOptions；前端不另抄常量） */
export type DifficultyOptions = components["schemas"]["DifficultyOptionsResponse"];
export type DifficultyBand = components["schemas"]["DifficultyBand"];
export type LexileBand = components["schemas"]["LexileBand"];
type BookCreate = components["schemas"]["BookCreateRequest"];
type BookUpdate = components["schemas"]["BookUpdateRequest"];
type PaginatedBooks = components["schemas"]["BookListResponse"];

export function apiListBooks(params: {
  page: number;
  page_size: number;
  keyword?: string;
  ar_pending?: boolean;
  status?: number;
  no_cover?: boolean;
  no_audio?: boolean;
  quiz_incomplete?: boolean;
  has_cover?: boolean;
  has_audio?: boolean;
  has_quiz?: boolean;
  sort?: string;
  order?: string;
  grade?: string;
  topic?: string;
  ar_band?: string;
  lexile_band?: string;
  lexile_pending?: boolean;
  lexile_invalid?: boolean;
  lexile_todo?: boolean;
  ar_irregular?: boolean;
  deleted?: boolean;
  created_from?: string;
  created_to?: string;
  /** 批 275：已删除页按删除时间筛（自然日闭区间） */
  deleted_from?: string;
  deleted_to?: string;
}): Promise<PaginatedBooks> {
  const query = new URLSearchParams({
    page: String(params.page),
    page_size: String(params.page_size),
  });
  if (params.keyword) query.set("keyword", params.keyword);
  if (params.ar_pending) query.set("ar_pending", "true");
  if (params.status !== undefined) query.set("status", String(params.status));
  if (params.no_cover) query.set("no_cover", "true");
  if (params.no_audio) query.set("no_audio", "true");
  if (params.quiz_incomplete) query.set("quiz_incomplete", "true");
  if (params.has_cover) query.set("has_cover", "true");
  if (params.has_audio) query.set("has_audio", "true");
  if (params.has_quiz) query.set("has_quiz", "true");
  if (params.sort) query.set("sort", params.sort);
  if (params.order) query.set("order", params.order);
  if (params.grade) query.set("grade", params.grade);
  if (params.topic) query.set("topic", params.topic);
  if (params.ar_band) query.set("ar_band", params.ar_band);
  if (params.lexile_band) query.set("lexile_band", params.lexile_band);
  if (params.lexile_pending) query.set("lexile_pending", "true");
  if (params.lexile_invalid) query.set("lexile_invalid", "true");
  if (params.lexile_todo) query.set("lexile_todo", "true");
  if (params.ar_irregular) query.set("ar_irregular", "true");
  if (params.deleted) query.set("deleted", "true");
  if (params.created_from) query.set("created_from", params.created_from);
  if (params.created_to) query.set("created_to", params.created_to);
  if (params.deleted_from) query.set("deleted_from", params.deleted_from);
  if (params.deleted_to) query.set("deleted_to", params.deleted_to);
  return request(`/api/admin/books?${query.toString()}`);
}

/** 批 272：导出当前筛选结果（不是本页）；文件名 books.xlsx。 */
export async function apiExportBooks(params: {
  keyword?: string;
  ar_pending?: boolean;
  status?: number;
  no_cover?: boolean;
  no_audio?: boolean;
  quiz_incomplete?: boolean;
  has_cover?: boolean;
  has_audio?: boolean;
  has_quiz?: boolean;
  grade?: string;
  topic?: string;
  ar_band?: string;
  lexile_band?: string;
  lexile_pending?: boolean;
  lexile_invalid?: boolean;
  lexile_todo?: boolean;
  ar_irregular?: boolean;
  deleted?: boolean;
  created_from?: string;
  created_to?: string;
  deleted_from?: string;
  deleted_to?: string;
}): Promise<void> {
  const query = new URLSearchParams();
  if (params.keyword) query.set("keyword", params.keyword);
  if (params.ar_pending) query.set("ar_pending", "true");
  if (params.status !== undefined) query.set("status", String(params.status));
  if (params.no_cover) query.set("no_cover", "true");
  if (params.no_audio) query.set("no_audio", "true");
  if (params.quiz_incomplete) query.set("quiz_incomplete", "true");
  if (params.has_cover) query.set("has_cover", "true");
  if (params.has_audio) query.set("has_audio", "true");
  if (params.has_quiz) query.set("has_quiz", "true");
  if (params.grade) query.set("grade", params.grade);
  if (params.topic) query.set("topic", params.topic);
  if (params.ar_band) query.set("ar_band", params.ar_band);
  if (params.lexile_band) query.set("lexile_band", params.lexile_band);
  if (params.lexile_pending) query.set("lexile_pending", "true");
  if (params.lexile_invalid) query.set("lexile_invalid", "true");
  if (params.lexile_todo) query.set("lexile_todo", "true");
  if (params.ar_irregular) query.set("ar_irregular", "true");
  if (params.deleted) query.set("deleted", "true");
  if (params.created_from) query.set("created_from", params.created_from);
  if (params.created_to) query.set("created_to", params.created_to);
  if (params.deleted_from) query.set("deleted_from", params.deleted_from);
  if (params.deleted_to) query.set("deleted_to", params.deleted_to);
  const token = localStorage.getItem("dmkwords_admin_token");
  const res = await fetch(`/api/admin/books/export?${query.toString()}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  handleAuthStatus(res.status);
  if (!res.ok) {
    throw new Error(
      ((await res.json().catch(() => ({}))) as { detail?: string }).detail ?? "导出失败",
    );
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "books.xlsx";
  a.click();
  URL.revokeObjectURL(url);
}

/** 难度档位清单（AR 8 档 / 蓝思 13 档）：下拉与筛选的唯一来源。 */
export function apiGetDifficultyOptions(): Promise<DifficultyOptions> {
  return request("/api/admin/books/difficulty-options");
}

export function apiCreateBook(body: BookCreate): Promise<Book> {
  return request("/api/admin/books", { method: "POST", body: JSON.stringify(body) });
}

export function apiGetBook(id: number): Promise<Book> {
  return request(`/api/admin/books/${id}`);
}

export function apiUpdateBook(id: number, body: BookUpdate): Promise<Book> {
  return request(`/api/admin/books/${id}`, { method: "PUT", body: JSON.stringify(body) });
}

// Q6（2026-12-05）：跨档 AR 按建议档一键修正（只对"不规范且有建议档"生效，必留审计）
export function apiFixArBand(id: number): Promise<Book> {
  return request(`/api/admin/books/${id}/fix-ar-band`, { method: "POST" });
}

export function apiToggleBookStatus(id: number): Promise<Book> {
  return request(`/api/admin/books/${id}/toggle-status`, { method: "POST" });
}

export function apiDeleteBook(id: number): Promise<{ detail: string }> {
  return request(`/api/admin/books/${id}`, { method: "DELETE" });
}

// B-13（2026-12-05）：恢复软删书目（仅超管；恢复后仍为下架）
export function apiRestoreBook(id: number): Promise<Book> {
  return request(`/api/admin/books/${id}/restore`, { method: "POST" });
}

export function apiBatchDeleteBooks(ids: number[]): Promise<{ detail: string; success: number; failed: number; errors: string[] }> {
  return request("/api/admin/books/batch-delete", { method: "POST", body: JSON.stringify({ ids }) });
}

export function apiBatchToggleBookStatus(
  ids: number[],
  status: 0 | 1
): Promise<{ detail: string; success: number; failed: number; errors: string[] }> {
  return request("/api/admin/books/batch-toggle-status", {
    method: "POST",
    body: JSON.stringify({ ids, status }),
  });
}

/** 批 312：按当前列表筛选条件批量上下架（不受每页 100 条限制）。 */
export type BookBulkFilter = Omit<
  components["schemas"]["BatchToggleStatusByFilterRequest"],
  "target_status"
>;

export function apiBatchToggleBookStatusByFilter(
  filters: BookBulkFilter,
  status: 0 | 1
): Promise<{ detail: string; success: number; failed: number; errors: string[] }> {
  return request("/api/admin/books/batch-toggle-status-by-filter", {
    method: "POST",
    body: JSON.stringify({ ...filters, target_status: status }),
  });
}

/** 报损·遗失（2026-10-12 拍板 P5）：不动在借记录，标状态 + 生成赔偿待办。
 *  2026-10-17（第四轮大审查 P1-10）：后端早已实现，管理端此前**没有入口**——
 *  副本行 409 文案指向的按钮不存在，运营只能走"归还→标记遗失"那条后果更差的链。 */
export function apiReportCopyDamage(
  copyId: number,
  body: { kind: "damage" | "lost"; reason: string }
): Promise<BookCopy> {
  return request(`/api/admin/copies/${copyId}/report-damage`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function apiListCopies(bookId: number): Promise<BookCopy[]> {
  return request(`/api/admin/books/${bookId}/copies`);
}

export function apiAddCopies(bookId: number, count: number): Promise<BookCopy[]> {
  return request(`/api/admin/books/${bookId}/copies?count=${count}`, { method: "POST" });
}

export function apiUpdateCopyStatus(
  copyId: number,
  body: { status: string; reason: string }
): Promise<BookCopy> {
  return request(`/api/admin/copies/${copyId}/status`, { method: "PUT", body: JSON.stringify(body) });
}

/** X-24（批 289）：作废副本（软删、不可恢复；有未结清借阅/进行中预约时后端拒绝）。 */
export function apiVoidCopy(copyId: number, body: { reason: string }): Promise<{ detail: string }> {
  return request(`/api/admin/copies/${copyId}/void`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

function uploadWithProgress(
  url: string,
  file: File,
  onProgress?: (percent: number) => void
): Promise<unknown> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const token = localStorage.getItem("dmkwords_admin_token");
    xhr.open("POST", url);
    // 2026-12-08 审计 P2-11：XHR 无默认超时——大文件/弱网下请求可能永久挂起
    xhr.timeout = 120000;
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) {
        onProgress(Math.round((event.loaded / event.total) * 100));
      }
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText));
        } catch {
          resolve(xhr.responseText);
        }
      } else {
        try { handleAuthStatus(xhr.status); } catch (e) { reject(e); return; }
        let detail = "上传失败";
        try {
          detail = JSON.parse(xhr.responseText).detail || detail;
        } catch {
          /* ignore */
        }
        reject(new Error(detail));
      }
    };
    xhr.onerror = () => reject(new Error("网络错误"));
    xhr.onabort = () => reject(new Error("上传已取消"));
    xhr.ontimeout = () => reject(new Error("上传超时，请检查网络后重试"));
    const form = new FormData();
    form.append("file", file);
    xhr.send(form);
  });
}

export function apiUploadCover(
  bookId: number,
  file: File,
  onProgress?: (percent: number) => void
): Promise<Book> {
  return uploadWithProgress(`/api/admin/books/${bookId}/cover`, file, onProgress) as Promise<Book>;
}

export function apiUploadAudio(
  bookId: number,
  file: File,
  onProgress?: (percent: number) => void
): Promise<Book> {
  return uploadWithProgress(`/api/admin/books/${bookId}/audio`, file, onProgress) as Promise<Book>;
}

export async function apiImportBooks(file: File): Promise<{
  total_rows: number;
  success_count: number;
  failed_count: number;
  errors: string[];
}> {
  const form = new FormData();
  form.append("file", file);
  const token = localStorage.getItem("dmkwords_admin_token");
  const res = await fetch("/api/admin/books/import", {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: form,
  });
  handleAuthStatus(res.status);
  if (!res.ok) throw new Error(((await res.json().catch(() => ({}))) as { detail?: string }).detail ?? "导入失败");
  return res.json();
}

export async function apiDownloadImportTemplate(): Promise<void> {
  const token = localStorage.getItem("dmkwords_admin_token");
  const res = await fetch("/api/admin/books/import-template", {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  handleAuthStatus(res.status);
  if (!res.ok) throw new Error(((await res.json().catch(() => ({}))) as { detail?: string }).detail ?? "模板下载失败");
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "books-import-template.xlsx";
  a.click();
  URL.revokeObjectURL(url);
}

export function apiListQuestions(bookId: number): Promise<QuizQuestion[]> {
  return request(`/api/admin/books/${bookId}/questions`);
}

export function apiCreateQuestion(
  bookId: number,
  body: {
    question_type: string;
    question_text: string;
    options: string[];
    answer: string;
  }
): Promise<QuizQuestion> {
  return request(`/api/admin/books/${bookId}/questions`, { method: "POST", body: JSON.stringify(body) });
}

export function apiUpdateQuestion(
  questionId: number,
  body: {
    question_type: string;
    question_text: string;
    options: string[];
    answer: string;
  }
): Promise<QuizQuestion> {
  return request(`/api/admin/questions/${questionId}`, { method: "PUT", body: JSON.stringify(body) });
}

export function apiMediaUrl(bookId: number, kind: "cover" | "audio", version?: string): string {
  // 2026-12-08 审计 P1-08：票据优先（10 分钟），拿不到才回退长期 token
  const extra: Record<string, string> = {};
  if (version) extra.v = version;
  const qs = mediaAuthQuery(extra);
  return `/api/admin/books/${bookId}/${kind}-media${qs ? `?${qs}` : ""}`;
}

export function apiToggleQuestion(id: number): Promise<QuizQuestion> {
  return request(`/api/admin/questions/${id}/toggle-active`, { method: "POST" });
}

export function apiDeleteQuestion(id: number): Promise<{ detail: string }> {
  return request(`/api/admin/questions/${id}`, { method: "DELETE" });
}

// ---------- B-10（2026-12-05）：首页运营位 ----------

export type OperationSlot = components["schemas"]["OperationSlotResponse"];
export type OperationSlotUpdate = components["schemas"]["OperationSlotUpdateRequest"];
export type OperationSlotPreview = components["schemas"]["OperationSlotPreviewResponse"];
export type SlotChild = components["schemas"]["OperationSlotChildItem"];

export function apiListOperationSlots(): Promise<OperationSlot[]> {
  return request("/api/admin/operation-slots");
}

export function apiUpdateOperationSlot(
  slotKey: string,
  body: OperationSlotUpdate
): Promise<OperationSlot> {
  return request(`/api/admin/operation-slots/${slotKey}`, {
    method: "PUT",
    body: JSON.stringify(body),
  });
}

/** 按孩子预览「今天实际会推荐什么」（2026-12-07 批 255）。 */
export function apiPreviewOperationSlot(
  slotKey: string,
  childId: number
): Promise<OperationSlotPreview> {
  return request(`/api/admin/operation-slots/${slotKey}/preview?child_id=${childId}`);
}

/** 运营位专用孩子选择器（只要求 book.manage；带 AR 值，最多 200 条）。 */
export function apiListSlotChildren(keyword?: string, limit = 100): Promise<SlotChild[]> {
  const q = new URLSearchParams({ limit: String(limit) });
  if (keyword && keyword.trim()) q.set("keyword", keyword.trim());
  return request(`/api/admin/operation-slots/children?${q.toString()}`);
}

/** 批 272：永久删除「已删除」书目（超管；原因必填；有历史记录会被拒绝）。 */
export function apiPurgeBook(id: number, reason: string): Promise<{ detail: string }> {
  return request(`/api/admin/books/${id}/purge`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

export type BookMediaImportJob = components["schemas"]["BookMediaImportJobResponse"];

/** 批 272：上传封面/音频 zip（带上传进度），后台建任务（返回 job，前端轮询处理进度）。 */
export function apiStartBookMediaImport(
  file: File,
  onProgress?: (percent: number) => void
): Promise<BookMediaImportJob> {
  return new Promise((resolve, reject) => {
    const token = localStorage.getItem("dmkwords_admin_token");
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/admin/books/media-import");
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) onProgress(Math.round((e.loaded * 100) / e.total));
    };
    xhr.onload = () => {
      handleAuthStatus(xhr.status);
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as BookMediaImportJob);
        } catch {
          reject(new Error("上传响应无法解析"));
        }
        return;
      }
      let detail = "上传失败";
      try {
        detail = (JSON.parse(xhr.responseText) as { detail?: string }).detail ?? detail;
      } catch {
        /* 非 JSON 响应 */
      }
      reject(new Error(detail));
    };
    xhr.onerror = () => reject(new Error("上传失败：网络中断"));
    const body = new FormData();
    body.append("file", file);
    xhr.send(body);
  });
}

export function apiGetBookMediaImport(jobId: number): Promise<BookMediaImportJob> {
  return request(`/api/admin/books/media-import/${jobId}`);
}

export function apiGetLatestBookMediaImport(): Promise<BookMediaImportJob | null> {
  return request("/api/admin/books/media-import/latest");
}

export function apiCancelBookMediaImport(jobId: number): Promise<BookMediaImportJob> {
  return request(`/api/admin/books/media-import/${jobId}/cancel`, { method: "POST" });
}


// ---------- 批 275：已删除页批量（恢复 / 永久删除 / 清空） ----------

export type BatchBookOutcome = {
  id: number;
  title: string;
  ok: boolean;
  reason: string;
};
export type BatchBookResult = {
  detail: string;
  success: number;
  failed: number;
  items: BatchBookOutcome[];
};
export type PurgePreview = { total_deleted: number; deletable: number; blocked: number };

export function apiBatchRestoreBooks(ids: number[]): Promise<BatchBookResult> {
  return request("/api/admin/books/batch-restore", {
    method: "POST",
    body: JSON.stringify({ ids }),
  });
}

export function apiBatchPurgeBooks(ids: number[], reason: string): Promise<BatchBookResult> {
  return request("/api/admin/books/batch-purge", {
    method: "POST",
    body: JSON.stringify({ ids, reason }),
  });
}

export function apiPurgePreview(): Promise<PurgePreview> {
  return request("/api/admin/books/purge-preview");
}

export function apiPurgeDeletable(reason: string, confirm_text: string): Promise<BatchBookResult> {
  return request("/api/admin/books/purge-deletable", {
    method: "POST",
    body: JSON.stringify({ reason, confirm_text }),
  });
}
