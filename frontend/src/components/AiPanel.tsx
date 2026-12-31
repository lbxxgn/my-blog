import { useCallback, useState } from 'react';
import type { BlockNoteEditor } from '@blocknote/core';
import type { Category } from '../types';
import { runAgentCopilot } from '../lib/api';
import type {
  CopilotEditProposal,
  CopilotResult,
  CopilotSuggestion,
  CopilotToolStep,
} from '../lib/api';

interface AiPanelProps {
  editor: BlockNoteEditor | null;
  title: string;
  csrfToken: string;
  aiOrganizeUrl: string;
  aiSummaryUrl: string;
  aiContinueUrl: string;
  aiRecommendUrl: string;
  tree: Category[];
  onTitleChange: (title: string) => void;
  onTagsChange: (tags: string) => void;
  onCategoryChange: (categoryId: number | '') => void;
  onDirty: () => void;
  aiEnabled: boolean;
  aiConfigured: boolean;
  docId?: number | null;
  categoryId?: number | '';
  currentTags?: string;
}

interface ChatTurn {
  role: 'user' | 'assistant';
  text: string;
  html?: string;
  trace?: CopilotToolStep[];
}

function flattenCategories(cats: Category[]): Category[] {
  return cats.reduce<Category[]>((acc, cat) => {
    acc.push(cat);
    if (cat.children) {
      acc.push(...flattenCategories(cat.children));
    }
    return acc;
  }, []);
}

export function AiPanel({
  editor,
  title,
  csrfToken,
  tree,
  onTitleChange,
  onTagsChange,
  onCategoryChange,
  onDirty,
  aiEnabled,
  aiConfigured,
  docId,
  categoryId,
  currentTags,
}: AiPanelProps) {
  const [loading, setLoading] = useState<string | null>(null);
  const [suggestion, setSuggestion] = useState<CopilotSuggestion | null>(null);
  const [summary, setSummary] = useState('');
  const [summaryHtml, setSummaryHtml] = useState('');
  const [proposalHtml, setProposalHtml] = useState('');
  const [proposal, setProposal] = useState<CopilotEditProposal | null>(null);
  const [recommendations, setRecommendations] = useState<Array<{ title?: string; url?: string }>>([]);
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [promptInput, setPromptInput] = useState('');
  const [status, setStatus] = useState('');

  const getMarkdown = useCallback(async () => {
    if (!editor) return '';
    return editor.blocksToMarkdownLossy(editor.document);
  }, [editor]);

  const getSelectionText = useCallback((): string => {
    if (!editor) return '';
    try {
      const sel = editor.getSelection();
      if (sel && sel.blocks.length > 0) {
        return window.getSelection()?.toString().trim() || '';
      }
    } catch {
      // 光标不在编辑器内时忽略选区
    }
    return '';
  }, [editor]);

  const pushTurn = (role: 'user' | 'assistant', text: string, trace?: CopilotToolStep[], html?: string) => {
    setTurns((prev) => [...prev.slice(-10), { role, text, trace, html }]);
  };

  const handleCopilotResult = (res: CopilotResult, preset: string) => {
    pushTurn('assistant', res.reply || '处理好了，看看下面的建议。', res.tool_trace, res.reply_html);
    if (preset === 'organize' || preset === 'title' || preset === 'tags') {
      const sug = res.suggestion;
      if (sug && (sug.title || sug.summary || (sug.tags && sug.tags.length))) {
        setSuggestion(sug);
      }
    }
    if (preset === 'summary') {
      const s = res.result_text || (res.suggestion?.summary ?? '') || res.reply;
      setSummary(s);
      setSummaryHtml(res.summary_html || '');
    }
    if (res.edit_proposal && res.result_text && preset !== 'summary') {
      setProposal({ ...res.edit_proposal, content: res.result_text });
      setProposalHtml(res.preview_html || '');
    }
    if (preset === 'recommend' && res.recommendations) {
      setRecommendations(res.recommendations);
    }
  };

  const runPreset = async (preset: string, label: string, loadingKey: string) => {
    if (!editor || loading) return;
    setLoading(loadingKey);
    setStatus(`${label}中（副驾驶会按需查你的旧文与记忆）…`);
    try {
      const content = await getMarkdown();
      const categories = flattenCategories(tree).map((c) => ({ id: c.id, name: c.name }));
      const curTags = (currentTags || '')
        .split(/[,，]/)
        .map((t) => t.trim())
        .filter(Boolean);
      const res = await runAgentCopilot(
        {
          surface: 'knowledge_blocknote',
          preset,
          title,
          content,
          content_format: 'markdown',
          selection_text: getSelectionText(),
          category_id: categoryId === '' || categoryId === undefined ? null : categoryId,
          tags: curTags,
          categories,
          post_id: docId || null,
          history: turns.slice(-6).map((t) => ({ role: t.role, content: t.text })),
          prompt: preset === 'polish' && getSelectionText() ? '请只润色我选中的这段文字' : '',
        },
        csrfToken
      );
      handleCopilotResult(res, preset);
      setStatus(`${label}完成，确认提案后再应用到正文`);
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setStatus(`${label}失败：` + msg);
      pushTurn('assistant', `${label}失败：` + msg);
    } finally {
      setLoading(null);
    }
  };

  const handleFreeform = async () => {
    const text = promptInput.trim();
    if (!text || !editor || loading) return;
    setLoading('chat');
    setPromptInput('');
    pushTurn('user', text);
    setStatus('副驾驶正在思考并查询相关资料…');
    try {
      const content = await getMarkdown();
      const categories = flattenCategories(tree).map((c) => ({ id: c.id, name: c.name }));
      const curTags = (currentTags || '')
        .split(/[,，]/)
        .map((t) => t.trim())
        .filter(Boolean);
      const selText = getSelectionText();
      const res = await runAgentCopilot(
        {
          surface: 'knowledge_blocknote',
          preset: 'chat',
          prompt: text,
          title,
          content,
          content_format: 'markdown',
          selection_text: selText,
          category_id: categoryId === '' || categoryId === undefined ? null : categoryId,
          tags: curTags,
          categories,
          post_id: docId || null,
          history: turns.slice(-6).map((t) => ({ role: t.role, content: t.text })),
        },
        csrfToken
      );
      handleCopilotResult(res, 'chat');
      setStatus('');
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      pushTurn('assistant', '这次没处理成：' + msg);
      setStatus(msg);
    } finally {
      setLoading(null);
    }
  };

  const applySuggestion = () => {
    if (!suggestion) return;
    if (suggestion.title) onTitleChange(suggestion.title);
    if (suggestion.tags?.length) onTagsChange(suggestion.tags.join(', '));
    if (suggestion.category?.id) onCategoryChange(suggestion.category.id);
    onDirty();
    setStatus('建议已应用到文稿信息，请记得保存');
  };

  const insertSummary = async () => {
    if (!editor || !summary) return;
    const blocks = await editor.tryParseMarkdownToBlocks(`**摘要：**${summary}`);
    const firstBlock = editor.document[0];
    if (firstBlock) {
      editor.insertBlocks(blocks, firstBlock.id, 'before');
    } else {
      editor.replaceBlocks(editor.document, blocks);
    }
    onDirty();
    setStatus('摘要已插入正文开头，请记得保存');
  };

  const applyProposal = async (modeOverride?: string) => {
    if (!editor || !proposal) return;
    const md = proposal.content.trim();
    if (!md) return;
    const mode = modeOverride || proposal.mode || 'insert';
    if (mode === 'replace_body' && !window.confirm('确定用这段提案替换整篇正文吗？（编辑器内可按 Ctrl/⌘+Z 撤销）')) {
      return;
    }
    try {
      const blocks = await editor.tryParseMarkdownToBlocks(md);
      if (!blocks.length) return;
      if (mode === 'replace_body') {
        editor.replaceBlocks(editor.document, blocks);
      } else if (mode === 'prepend') {
        const firstBlock = editor.document[0];
        if (firstBlock) editor.insertBlocks(blocks, firstBlock.id, 'before');
        else editor.replaceBlocks(editor.document, blocks);
      } else if (mode === 'append') {
        const lastBlock = editor.document[editor.document.length - 1];
        if (lastBlock) editor.insertBlocks(blocks, lastBlock.id, 'after');
        else editor.replaceBlocks(editor.document, blocks);
      } else if (mode === 'replace_selection') {
        const sel = editor.getSelection();
        if (sel && sel.blocks.length > 0) {
          editor.replaceBlocks(sel.blocks, blocks);
        } else {
          const refBlock = editor.getTextCursorPosition().block;
          editor.insertBlocks(blocks, refBlock.id, 'after');
        }
      } else {
        const refBlock = editor.getTextCursorPosition().block || editor.document[editor.document.length - 1];
        if (refBlock) editor.insertBlocks(blocks, refBlock.id, 'after');
        else editor.replaceBlocks(editor.document, blocks);
      }
      onDirty();
      setStatus('提案已应用到编辑器，请检查后继续编辑或保存（可按 Ctrl/⌘+Z 撤销）');
    } catch (e) {
      setStatus('应用失败：' + (e instanceof Error ? e.message : String(e)));
    }
  };

  if (!editor) {
    return <div className="kb-panel-empty">编辑器加载中...</div>;
  }

  return (
    <div className="kb-ai-panel">
      <h4>AI 写作副驾驶</h4>
      {!aiConfigured && (
        <div className="kb-ai-status">
          AI 尚未配置，当前只能提供规则建议。<a href="/admin/ai/configure">前往 AI 设置</a>
        </div>
      )}
      {!aiEnabled && aiConfigured && (
        <div className="kb-ai-status">
          AI 功能已关闭，当前只能提供规则建议。
        </div>
      )}

      <div className="kb-ai-section kb-ai-chat">
        <div className="kb-ai-status" style={{ marginBottom: 8 }}>
          同一个副驾驶可调用你的记忆、旧文素材和看图工具，只生成提案、确认后应用。
        </div>
        {turns.length > 0 && (
          <div className="kb-ai-turns" style={{ display: 'grid', gap: 8, marginBottom: 8, maxHeight: 260, overflowY: 'auto' }}>
            {turns.map((t, i) => (
              <div
                key={i}
                className="kb-ai-suggestion"
                style={{
                  padding: '8px 10px',
                  background: t.role === 'user' ? 'rgba(59,118,224,0.1)' : undefined,
                  whiteSpace: 'pre-wrap',
                }}
              >
                {t.role === 'assistant' && t.html ? (
                  <div className="kb-ai-markdown" dangerouslySetInnerHTML={{ __html: t.html }} />
                ) : (
                  <div>{t.text}</div>
                )}
                {t.trace && t.trace.length > 0 && (
                  <div style={{ marginTop: 4, fontSize: 11, opacity: 0.75 }}>
                    {t.trace.map((s, idx) => (
                      <span key={idx} style={{ marginRight: 8 }}>✓ {s.summary || '已处理'}</span>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
        <textarea
          className="kb-ai-input"
          rows={3}
          style={{ width: '100%', boxSizing: 'border-box', marginBottom: 6, padding: 8, borderRadius: 8 }}
          placeholder="让副驾驶帮你做什么？（例如：参考我以前写过的笔记润色这段 / 帮我补一段关于 X 的论证）"
          value={promptInput}
          onChange={(e) => setPromptInput(e.target.value)}
        />
        <button className="kb-ai-btn" onClick={handleFreeform} disabled={loading !== null || !promptInput.trim()}>
          {loading === 'chat' ? '思考中...' : '发给副驾驶'}
        </button>
      </div>

      <div className="kb-ai-section">
        <div className="kb-ai-quick-actions">
          <button className="kb-ai-btn" onClick={() => runPreset('organize', '整理', 'organize')} disabled={loading !== null}>
            {loading === 'organize' ? '整理中...' : '整理标题/摘要/标签'}
          </button>
          <button className="kb-ai-btn" onClick={() => runPreset('summary', '摘要生成', 'summary')} disabled={loading !== null}>
            {loading === 'summary' ? '生成中...' : '生成摘要'}
          </button>
          <button className="kb-ai-btn" onClick={() => runPreset('continue', '续写', 'continue')} disabled={loading !== null}>
            {loading === 'continue' ? '续写中...' : 'AI 续写'}
          </button>
          <button className="kb-ai-btn kb-ai-btn-secondary" onClick={() => runPreset('polish', '润色', 'polish')} disabled={loading !== null}>
            {loading === 'polish' ? '润色中...' : '润色选中段/全文'}
          </button>
          <button className="kb-ai-btn kb-ai-btn-secondary" onClick={() => runPreset('recommend', '素材检索', 'recommend')} disabled={loading !== null}>
            {loading === 'recommend' ? '查找中...' : '找我的相关旧素材'}
          </button>
        </div>

        {suggestion && (
          <div className="kb-ai-suggestion">
            <p><strong>标题：</strong>{suggestion.title || '-'}</p>
            {suggestion.summary && <p><strong>摘要：</strong>{suggestion.summary}</p>}
            <p><strong>标签：</strong>{suggestion.tags?.join(', ') || '-'}</p>
            {suggestion.category && <p><strong>目录：</strong>{suggestion.category.name}</p>}
            <button className="kb-ai-btn kb-ai-btn-secondary" onClick={applySuggestion}>
              应用建议
            </button>
          </div>
        )}

        {summary && (
          <div className="kb-ai-suggestion">
            {summaryHtml ? (
              <div className="kb-ai-markdown" dangerouslySetInnerHTML={{ __html: summaryHtml }} />
            ) : (
              <p>{summary}</p>
            )}
            <button className="kb-ai-btn kb-ai-btn-secondary" onClick={insertSummary}>
              插入摘要到开头
            </button>
          </div>
        )}

        {proposal && proposal.content && (
          <div className="kb-ai-suggestion">
            <p><strong>修改提案预览（未应用到正文）</strong></p>
            {proposalHtml ? (
              <div
                className="kb-ai-markdown"
                style={{ fontSize: 13, maxHeight: 220, overflowY: 'auto', marginBottom: 6 }}
                dangerouslySetInnerHTML={{ __html: proposalHtml }}
              />
            ) : (
              <div style={{ whiteSpace: 'pre-wrap', fontSize: 13, maxHeight: 220, overflowY: 'auto', marginBottom: 6 }}>
                {proposal.content}
              </div>
            )}
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
              <button className="kb-ai-btn kb-ai-btn-secondary" onClick={() => applyProposal('insert')}>
                插入光标块后
              </button>
              <button className="kb-ai-btn kb-ai-btn-secondary" onClick={() => applyProposal('append')}>
                追加到末尾
              </button>
              <button className="kb-ai-btn kb-ai-btn-secondary" onClick={() => applyProposal('replace_selection')}>
                替换选中块
              </button>
              {proposal.mode === 'replace_body' && (
                <button className="kb-ai-btn" onClick={() => applyProposal('replace_body')}>
                  替换全文
                </button>
              )}
            </div>
          </div>
        )}

        {recommendations.length > 0 && (
          <div className="kb-ai-suggestion">
            <p><strong>相关旧素材</strong></p>
            {recommendations.map((r, i) => (
              <div key={i} style={{ marginBottom: 4 }}>
                {r.url ? (
                  <a href={r.url} target="_blank" rel="noreferrer">{r.title || '未命名记录'}</a>
                ) : (
                  <span>{r.title || '未命名记录'}</span>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {status && <div className="kb-ai-status">{status}</div>}
    </div>
  );
}
