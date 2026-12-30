import { describe, expect, it, beforeEach, afterEach, vi } from 'vitest';
import {
  fetchAiStatus,
  getDeviceLabel,
  getDeviceToken,
  requestRelated,
  saveDoc,
} from './api';

function setUserAgent(ua: string) {
  Object.defineProperty(window.navigator, 'userAgent', {
    value: ua,
    configurable: true,
  });
}

const UA = {
  chromeMac:
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
  edgeWindows:
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 Edg/120.0.0.0',
  firefoxLinux:
    'Mozilla/5.0 (X11; Linux x86_64; rv:121.0) Gecko/20100101 Firefox/121.0',
  safariIPhone:
    'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1',
  unknown: 'curl/8.4.0',
};

describe('getDeviceLabel', () => {
  beforeEach(() => setUserAgent(UA.chromeMac));

  it('识别 Chrome + macOS', () => {
    expect(getDeviceLabel()).toBe('Chrome on macOS');
  });

  it('识别 Edge + Windows', () => {
    setUserAgent(UA.edgeWindows);
    expect(getDeviceLabel()).toBe('Edge on Windows');
  });

  it('识别 Firefox + Linux', () => {
    setUserAgent(UA.firefoxLinux);
    expect(getDeviceLabel()).toBe('Firefox on Linux');
  });

  it('识别 iOS Safari', () => {
    setUserAgent(UA.safariIPhone);
    expect(getDeviceLabel()).toBe('Safari on iOS');
  });

  it('无法识别时给出兜底文案', () => {
    setUserAgent(UA.unknown);
    expect(getDeviceLabel()).toBe('Browser on Unknown OS');
  });
});

describe('getDeviceToken', () => {
  beforeEach(() => sessionStorage.clear());

  it('同一会话内保持稳定', () => {
    const first = getDeviceToken();
    expect(first).toBeTruthy();
    expect(getDeviceToken()).toBe(first);
    expect(sessionStorage.getItem('kb_draft_device_token')).toBe(first);
  });

  it('不同会话（清空 sessionStorage）会生成新 token', () => {
    const first = getDeviceToken();
    sessionStorage.clear();
    expect(getDeviceToken()).not.toBe(first);
  });
});

function mockFetch(response: { ok: boolean; status: number; body: unknown }) {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: response.ok,
    status: response.status,
    json: () => Promise.resolve(response.body),
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('fetchAiStatus', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('把后端返回转成布尔值', async () => {
    const fetchMock = mockFetch({
      ok: true,
      status: 200,
      body: { ai_enabled: 1, ai_configured: null },
    });
    await expect(fetchAiStatus('/admin/ai/status')).resolves.toEqual({
      ai_enabled: true,
      ai_configured: false,
    });
    expect(fetchMock).toHaveBeenCalledWith('/admin/ai/status', {
      headers: { Accept: 'application/json' },
    });
  });
});

describe('saveDoc', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('成功时返回保存结果', async () => {
    mockFetch({ ok: true, status: 200, body: { success: true, doc_id: 7 } });
    const formData = new FormData();
    await expect(saveDoc('/kb/new', 'csrf', formData)).resolves.toEqual({
      success: true,
      doc_id: 7,
    });
  });

  it('401 时给出登录过期提示', async () => {
    mockFetch({ ok: false, status: 401, body: {} });
    await expect(saveDoc('/kb/new', 'csrf', new FormData())).rejects.toThrow(
      '登录已过期，请重新登录'
    );
  });

  it('优先使用后端错误信息', async () => {
    mockFetch({ ok: false, status: 400, body: { error: '标题不能为空' } });
    await expect(saveDoc('/kb/new', 'csrf', new FormData())).rejects.toThrow('标题不能为空');
  });
});

describe('requestRelated', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('保留状态码与错误码，便于识别未配置 embedding', async () => {
    mockFetch({
      ok: false,
      status: 400,
      body: { error: 'embedding_not_configured' },
    });
    await expect(
      requestRelated('/kb/related', 'csrf', { text: 'abc', exclude_type: 'doc', limit: 8 })
    ).resolves.toEqual({
      ok: false,
      status: 400,
      data: { error: 'embedding_not_configured' },
    });
  });
});

describe('runAgentCopilot', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('向统一副驾驶接口发送带 CSRF 的 JSON 请求并返回结构化提案', async () => {
    const fakeResp = {
      success: true,
      reply: '已整理修改方案',
      edit_mode: 'append',
      result_text: '续写段落',
      edit_proposal: { mode: 'append', content: '续写段落' },
      tool_trace: [{ name: 'search_records', ok: true, summary: '检索到 1 篇相关资料' }],
    };
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => fakeResp,
    });
    vi.stubGlobal('fetch', fetchMock);

    const { runAgentCopilot } = await import('./api');
    const res = await runAgentCopilot(
      { surface: 'knowledge_blocknote', preset: 'continue', title: '测试', content: '正文' },
      'csrf-123'
    );
    expect(res.success).toBe(true);
    expect(res.edit_mode).toBe('append');
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, opts] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/api/agent/copilot');
    expect(opts.method).toBe('POST');
    expect((opts.headers as Record<string, string>)['X-CSRFToken']).toBe('csrf-123');
    expect(JSON.parse(String(opts.body)).surface).toBe('knowledge_blocknote');
  });

  it('后端返回 success=false 时抛出错误信息', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 400,
      json: async () => ({ success: false, error: '请先输入想让副驾驶帮你做什么' }),
    });
    vi.stubGlobal('fetch', fetchMock);
    const { runAgentCopilot } = await import('./api');
    await expect(
      runAgentCopilot({ surface: 'knowledge_blocknote', preset: 'chat', prompt: '' }, 'csrf')
    ).rejects.toThrow('请先输入想让副驾驶帮你做什么');
  });
});

describe('saveDoc 版本冲突处理（P1-8）', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('409 且 conflict=true 时抛出 SaveConflictError 并携带最新版本内容', async () => {
    mockFetch({
      ok: false,
      status: 409,
      body: {
        success: false,
        conflict: true,
        error: '文档已被其他窗口或设备保存了新版本',
        latest_doc: { title: '对方标题', content: '对方最新正文', updated_at: '2026-12-30 12:00:00' },
      },
    });
    const formData = new FormData();
    formData.set('base_updated_at', '2026-12-30 11:00:00');

    const { SaveConflictError } = await import('./api');
    try {
      await saveDoc('/kb/edit/1', 'csrf', formData);
      throw new Error('预期抛出 SaveConflictError，但请求成功返回了');
    } catch (err) {
      expect(err).toBeInstanceOf(SaveConflictError);
      expect((err as InstanceType<typeof SaveConflictError>).latestDoc).toEqual({
        title: '对方标题',
        content: '对方最新正文',
        updated_at: '2026-12-30 12:00:00',
      });
    }
  });

  it('保存成功时返回后端新的 updated_at 基准', async () => {
    mockFetch({ ok: true, status: 200, body: { success: true, doc_id: 7, updated_at: '2026-12-30 12:01:00' } });
    const formData = new FormData();
    const data = await saveDoc('/kb/edit/7', 'csrf', formData);
    expect(data.updated_at).toBe('2026-12-30 12:01:00');
  });
});
