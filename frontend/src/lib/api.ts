import { Category } from '../types';

async function postJson(url: string, body: object, csrfToken: string) {
  const res = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-CSRFToken': csrfToken,
      'Accept': 'application/json',
    },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok || !data.success) {
    throw new Error(data.error || `请求失败 (${res.status})`);
  }
  return data;
}

export interface AiStatus {
  ai_enabled: boolean;
  ai_configured: boolean;
}

/** 读取后台 AI 功能开关与模型配置状态。 */
export async function fetchAiStatus(url = '/admin/ai/status'): Promise<AiStatus> {
  const res = await fetch(url, { headers: { Accept: 'application/json' } });
  const data = await res.json().catch(() => ({}));
  return {
    ai_enabled: Boolean(data.ai_enabled),
    ai_configured: Boolean(data.ai_configured),
  };
}

/** 生成一个可读的设备标签（浏览器 + 系统），用于草稿冲突检测与展示。 */
export function getDeviceLabel(): string {
  const ua = typeof navigator !== 'undefined' ? navigator.userAgent : '';
  let browser = 'Browser';
  if (ua.includes('Edg')) browser = 'Edge';
  else if (ua.includes('Chrome')) browser = 'Chrome';
  else if (ua.includes('Firefox')) browser = 'Firefox';
  else if (ua.includes('Safari')) browser = 'Safari';
  let os = 'Unknown OS';
  if (ua.includes('Windows')) os = 'Windows';
  else if (ua.includes('Android')) os = 'Android';
  else if (ua.includes('iPhone') || ua.includes('iPad')) os = 'iOS';
  else if (ua.includes('Mac OS')) os = 'macOS';
  else if (ua.includes('Linux')) os = 'Linux';
  return `${browser} on ${os}`;
}

/** 每个标签页一个稳定 token，用于区分同设备多标签的草稿。 */
export function getDeviceToken(): string {
  try {
    let token = sessionStorage.getItem('kb_draft_device_token');
    if (!token) {
      token = (crypto && typeof crypto.randomUUID === 'function')
        ? crypto.randomUUID()
        : `tab-${Date.now()}-${Math.random().toString(36).slice(2)}`;
      sessionStorage.setItem('kb_draft_device_token', token);
    }
    return token;
  } catch {
    return `tab-${Date.now()}-${Math.random().toString(36).slice(2)}`;
  }
}

export interface AutoSaveResult {
  success: boolean;
  saved_at?: string;
  status?: 'saved' | 'conflict_detected';
  other_drafts?: ConflictDraft[];
  error?: string;
}

export interface ConflictDraft {
  id: number;
  title?: string;
  content?: string;
  device_info?: string;
  updated_at?: string;
}

export async function autoSaveDoc(
  url: string,
  csrfToken: string,
  payload: { title?: string; content: string; device_info?: string; device_token?: string; content_format?: string }
): Promise<AutoSaveResult> {
  return postJson(url, payload, csrfToken);
}

export async function loadDraftById(draftId: number): Promise<ConflictDraft | null> {
  const res = await fetch(`/api/drafts/${draftId}`, { headers: { Accept: 'application/json' } });
  const data = await res.json().catch(() => ({}));
  return (data && data.draft) || null;
}

export async function loadDraft(url: string): Promise<{
  success: boolean;
  draft?: { title?: string; content: string; saved_at: string } | null;
}> {
  const res = await fetch(url, { headers: { Accept: 'application/json' } });
  return res.json().catch(() => ({ success: false, draft: null }));
}

export async function uploadImage(
  url: string,
  csrfToken: string,
  file: File
): Promise<string> {
  const formData = new FormData();
  formData.append('file', file);
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'X-CSRFToken': csrfToken },
    body: formData,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok || !data.success || !data.url) {
    throw new Error(data.error || '图片上传失败');
  }
  return data.url;
}

export interface LatestDocVersion {
  title?: string;
  content?: string;
  updated_at?: string;
}

export interface SaveDocResult {
  success: boolean;
  doc_id?: number;
  edit_url?: string;
  autosave_url?: string;
  redirect?: string;
  updated_at?: string;
  error?: string;
}

/** 正式保存遇到 409 乐观锁版本冲突时抛出，携带服务端最新版本供用户恢复或确认覆盖。 */
export class SaveConflictError extends Error {
  latestDoc?: LatestDocVersion;

  constructor(message: string, latestDoc?: LatestDocVersion) {
    super(message);
    this.name = 'SaveConflictError';
    this.latestDoc = latestDoc;
  }
}

/** 提交知识库文档表单（含标题、目录、正文等），失败时抛出可直接展示的错误。 */
export async function saveDoc(
  url: string,
  csrfToken: string,
  formData: FormData
): Promise<SaveDocResult> {
  const res = await fetch(url, {
    method: 'POST',
    headers: {
      'X-CSRFToken': csrfToken,
      'X-Requested-With': 'XMLHttpRequest',
      Accept: 'application/json',
    },
    body: formData,
  });
  const data = (await res.json().catch(() => ({}))) as SaveDocResult & {
    conflict?: boolean;
    latest_doc?: LatestDocVersion;
  };
  if (res.status === 409 && data.conflict) {
    throw new SaveConflictError(data.error || '文档已被其他窗口或设备修改', data.latest_doc);
  }
  if (!res.ok || !data.success) {
    throw new Error(
      data.error ||
        (res.status === 401 ? '登录已过期，请重新登录' : `保存失败 (${res.status})`)
    );
  }
  return data;
}

export interface RelatedItem {
  source_type: string;
  source_id: number;
  title: string;
  excerpt: string;
  url: string | null;
  score: number;
}

export interface RelatedResponse {
  ok: boolean;
  status: number;
  data: { items?: RelatedItem[]; error?: string };
}

/** 请求相关内容推荐；保留 HTTP 状态码，便于区分“未配置 embedding”等情况。 */
export async function requestRelated(
  url: string,
  csrfToken: string,
  payload: { text: string; exclude_type?: string; exclude_id?: number; limit?: number },
  signal?: AbortSignal
): Promise<RelatedResponse> {
  const res = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-CSRFToken': csrfToken,
      Accept: 'application/json',
    },
    body: JSON.stringify(payload),
    signal,
  });
  const data = (await res.json().catch(() => ({}))) as RelatedResponse['data'];
  return { ok: res.ok, status: res.status, data };
}

export interface CopilotToolStep {
  name?: string;
  ok?: boolean;
  summary?: string;
}

export interface CopilotEditProposal {
  mode: string;
  content: string;
  format?: string;
  note?: string;
}

export interface CopilotSuggestion {
  title?: string;
  summary?: string;
  tags?: string[];
  category?: Category | null;
  content_type?: string;
  source?: string;
}

export interface CopilotResult {
  success: boolean;
  reply: string;
  result_text?: string;
  result_html?: string;
  reply_html?: string;
  preview_html?: string;
  summary_html?: string;
  edit_mode?: string;
  edit_proposal?: CopilotEditProposal | null;
  suggestion?: CopilotSuggestion | null;
  tags?: string[];
  suggested_title?: string;
  recommendations?: Array<{ id?: number; title?: string; url?: string; excerpt?: string }>;
  tool_trace?: CopilotToolStep[];
}

export interface CopilotRequestBody {
  surface: 'blog_quill' | 'knowledge_blocknote';
  preset?: string;
  prompt?: string;
  title?: string;
  content?: string;
  content_format?: 'markdown' | 'html';
  selection_text?: string;
  category_id?: number | null;
  tags?: string[];
  categories?: Array<{ id: number; name: string }>;
  post_id?: number | null;
  history?: Array<{ role: 'user' | 'assistant'; content: string }>;
}

/** 知识库编辑器与博客 Quill 侧栏共用的统一 Agent 副驾驶入口。 */
export async function runAgentCopilot(
  body: CopilotRequestBody,
  csrfToken: string,
  url = '/api/agent/copilot'
): Promise<CopilotResult> {
  return postJson(url, body, csrfToken) as Promise<CopilotResult>;
}
