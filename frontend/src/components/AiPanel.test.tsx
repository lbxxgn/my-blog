import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AiPanel } from './AiPanel';
import { runAgentCopilot } from '../lib/api';
import type { BlockNoteEditor } from '@blocknote/core';

vi.mock('../lib/api', () => ({
  runAgentCopilot: vi.fn(),
}));

const mockedCopilot = vi.mocked(runAgentCopilot);

function makeEditor() {
  return {
    document: [{ id: 'b1' }, { id: 'b2' }],
    blocksToMarkdownLossy: vi.fn(async () => '# 草稿正文\n原内容'),
    tryParseMarkdownToBlocks: vi.fn(async (md: string) => [{ id: 'nb', content: md }]),
    insertBlocks: vi.fn(),
    replaceBlocks: vi.fn(),
    getSelection: vi.fn(() => undefined),
    getTextCursorPosition: vi.fn(() => ({ block: { id: 'b2' } })),
  };
}

describe('AiPanel（统一副驾驶）', () => {
  beforeEach(() => {
    mockedCopilot.mockReset();
  });
  afterEach(() => cleanup());

  it('自由对话调统一接口并在点追加后调用编辑器插入块', async () => {
    mockedCopilot.mockResolvedValueOnce({
      success: true,
      reply: '查到旧文并写好了衔接段，确认后追加。',
      result_text: '补充的新段落内容',
      edit_mode: 'append',
      edit_proposal: { mode: 'append', content: '补充的新段落内容', format: 'markdown' },
      tool_trace: [{ name: 'search_records', ok: true, summary: '检索到 1 篇相关资料' }],
    });
    const editor = makeEditor();
    render(
      <AiPanel
        editor={editor as unknown as BlockNoteEditor}
        title="测试文档"
        csrfToken="csrf"
        aiOrganizeUrl="/admin/ai/organize-content"
        aiSummaryUrl="/admin/ai/generate-summary"
        aiContinueUrl="/admin/ai/continue-writing"
        aiRecommendUrl="/admin/ai/recommend-posts"
        tree={[]}
        onTitleChange={vi.fn()}
        onTagsChange={vi.fn()}
        onCategoryChange={vi.fn()}
        onDirty={vi.fn()}
        aiEnabled={true}
        aiConfigured={true}
        docId={42}
      />
    );

    fireEvent.change(screen.getByPlaceholderText(/让副驾驶帮你做什么/), {
      target: { value: '结合我以前笔记补一段' },
    });
    fireEvent.click(screen.getByRole('button', { name: '发给副驾驶' }));

    await waitFor(() => expect(mockedCopilot).toHaveBeenCalledTimes(1));
    const body = mockedCopilot.mock.calls[0][0];
    expect(body.surface).toBe('knowledge_blocknote');
    expect(body.preset).toBe('chat');
    expect(body.post_id).toBe(42);
    expect(body.content).toContain('草稿正文');

    await screen.findByText('查到旧文并写好了衔接段，确认后追加。');
    expect(screen.getByText(/检索到 1 篇相关资料/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '追加到末尾' }));
    await waitFor(() => expect(editor.insertBlocks).toHaveBeenCalledTimes(1));
    expect(editor.tryParseMarkdownToBlocks).toHaveBeenCalledWith('补充的新段落内容');
  });

  it('整理建议可一键应用到标题、标签和分类', async () => {
    mockedCopilot.mockResolvedValueOnce({
      success: true,
      reply: '整理好了，确认可应用。',
      suggestion: {
        title: '新建议标题',
        summary: '新摘要',
        tags: ['效率', '写作'],
        category: { id: 7, name: '方法' },
        source: 'agent',
      },
      tool_trace: [],
    });
    const onTitleChange = vi.fn();
    const onTagsChange = vi.fn();
    const onCategoryChange = vi.fn();
    render(
      <AiPanel
        editor={makeEditor() as unknown as BlockNoteEditor}
        title="旧标题"
        csrfToken="csrf"
        aiOrganizeUrl="/admin/ai/organize-content"
        aiSummaryUrl="/admin/ai/generate-summary"
        aiContinueUrl="/admin/ai/continue-writing"
        aiRecommendUrl="/admin/ai/recommend-posts"
        tree={[]}
        onTitleChange={onTitleChange}
        onTagsChange={onTagsChange}
        onCategoryChange={onCategoryChange}
        onDirty={vi.fn()}
        aiEnabled={true}
        aiConfigured={true}
      />
    );

    fireEvent.click(screen.getByRole('button', { name: '整理标题/摘要/标签' }));
    await waitFor(() => expect(mockedCopilot).toHaveBeenCalledTimes(1));
    expect(mockedCopilot.mock.calls[0][0].preset).toBe('organize');

    fireEvent.click(await screen.findByRole('button', { name: '应用建议' }));
    expect(onTitleChange).toHaveBeenCalledWith('新建议标题');
    expect(onTagsChange).toHaveBeenCalledWith('效率, 写作');
    expect(onCategoryChange).toHaveBeenCalledWith(7);
  });
});

describe('AiPanel Markdown 渲染', () => {
  afterEach(() => cleanup());

  it('优先渲染服务端清洗后的回复与提案 HTML，应用时仍传原始 Markdown', async () => {
    mockedCopilot.mockReset();
    mockedCopilot.mockResolvedValueOnce({
      success: true,
      reply: '重点如下',
      reply_html: '<p>重点如下：</p><ul><li><strong>关键结论</strong></li></ul>',
      result_text: '**关键结论** 原文',
      preview_html: '<p><strong>关键结论</strong> 原文</p>',
      edit_mode: 'append',
      edit_proposal: { mode: 'append', content: '**关键结论** 原文', format: 'markdown' },
      tool_trace: [],
    });
    const editor = makeEditor();
    const { container } = render(
      <AiPanel
        editor={editor as unknown as BlockNoteEditor}
        title="测试文档"
        csrfToken="csrf"
        aiOrganizeUrl="/admin/ai/organize-content"
        aiSummaryUrl="/admin/ai/generate-summary"
        aiContinueUrl="/admin/ai/continue-writing"
        aiRecommendUrl="/admin/ai/recommend-posts"
        tree={[]}
        onTitleChange={vi.fn()}
        onTagsChange={vi.fn()}
        onCategoryChange={vi.fn()}
        onDirty={vi.fn()}
        aiEnabled={true}
        aiConfigured={true}
      />
    );

    fireEvent.change(screen.getByPlaceholderText(/让副驾驶帮你做什么/), {
      target: { value: '总结重点' },
    });
    fireEvent.click(screen.getByRole('button', { name: '发给副驾驶' }));

    const matches = await screen.findAllByText('关键结论');
    expect(matches.length).toBeGreaterThan(0);
    expect(container.querySelector('.kb-ai-markdown strong')?.textContent).toBe('关键结论');
    fireEvent.click(screen.getByRole('button', { name: '追加到末尾' }));
    await waitFor(() => expect(editor.insertBlocks).toHaveBeenCalledTimes(1));
    expect(editor.tryParseMarkdownToBlocks).toHaveBeenCalledWith('**关键结论** 原文');
  });
});
