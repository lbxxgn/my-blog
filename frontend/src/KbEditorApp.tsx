import { useCallback, useEffect, useRef, useState } from 'react';
import { BlockNoteEditor } from '@blocknote/core';
import { flushSync } from 'react-dom';
import { KbBlockNoteEditor } from './components/KbBlockNoteEditor';
import { AiPanel } from './components/AiPanel';
import { TocPanel } from './components/TocPanel';
import { MetaPanel } from './components/MetaPanel';
import { RelatedPanel } from './components/RelatedPanel';
import { useAutoSave } from './hooks/useAutoSave';
import { fetchAiStatus, getDeviceToken, SaveConflictError, saveDoc, LatestDocVersion } from './lib/api';
import { EditorInitData } from './types';

interface KbEditorAppProps {
  init: EditorInitData;
}

export function KbEditorApp({ init }: KbEditorAppProps) {
  const formRef = useRef<HTMLFormElement>(null);
  const contentFieldRef = useRef<HTMLInputElement>(null);
  const [title, setTitle] = useState(init.doc?.title || '');
  const [categoryId, setCategoryId] = useState<number | ''>(
    init.doc?.category_id || init.preselectCat || ''
  );
  const [tags, setTags] = useState(
    init.tags?.map((t) => t.name).join(', ') || ''
  );
  const [sortOrder, setSortOrder] = useState(init.doc?.sort_order ?? 0);
  const [isPublished, setIsPublished] = useState(
    init.isNew ? false : (init.doc?.is_published ?? false)
  );
  const [editorInstance, setEditorInstance] = useState<BlockNoteEditor | null>(null);
  const editorRef = useRef<BlockNoteEditor | null>(null);
  const [activePanel, setActivePanel] = useState<'toc' | 'meta' | 'related'>('toc');
  const [isSaving, setIsSaving] = useState(false);
  const [aiEnabled, setAiEnabled] = useState(false);
  const [aiConfigured, setAiConfigured] = useState(false);
  const [saveStatus, setSaveStatus] = useState<'idle' | 'saving' | 'saved' | 'error'>('idle');
  const [statusMessage, setStatusMessage] = useState('未修改');
  // 新建文档首次保存后切换为"编辑已有文档"，避免重复创建
  const [isNewDoc, setIsNewDoc] = useState(init.isNew);
  const [docId, setDocId] = useState<number | undefined>(init.doc?.id);
  const [saveUrl, setSaveUrl] = useState(init.saveUrl);
  const [autoSaveUrl, setAutoSaveUrl] = useState(init.autoSaveUrl);
  const [dirty, setDirty] = useState(false);
  const dirtyRef = useRef(false);
  const navigatingRef = useRef(false);
  const baseUpdatedAtRef = useRef<string | null>(
    (init.doc as { updated_at?: string } | null)?.updated_at || null
  );
  const [saveConflict, setSaveConflict] = useState<{ latestDoc?: LatestDocVersion } | null>(null);

  const { draftInfo, draft, conflict, dismissDraft, dismissConflict, clearLocalDraft, markDirty } = useAutoSave({
    docId,
    autoSaveUrl,
    draftUrl: init.draftUrl,
    csrfToken: init.csrfToken,
    isNew: isNewDoc,
    docUpdatedAt: (init.doc as { updated_at?: string } | null)?.updated_at || null,
    getContent: async () => {
      if (!editorInstance) return { title, content: '' };
      const md = await editorInstance.blocksToMarkdownLossy(editorInstance.document);
      return { title, content: md };
    },
  });

  const handleDirty = useCallback(() => {
    markDirty();
    setDirty(true);
  }, [markDirty]);

  useEffect(() => {
    fetchAiStatus()
      .then((status) => {
        setAiEnabled(status.ai_enabled);
        setAiConfigured(status.ai_configured);
      })
      .catch(() => {
        setAiEnabled(false);
        setAiConfigured(false);
      });
  }, []);

  const handleEditorChange = useCallback(() => {
    handleDirty();
    setSaveStatus('idle');
    setStatusMessage('有未保存修改');
  }, [handleDirty]);

  const handleSave = useCallback(async (stay: boolean, options?: { force?: boolean }) => {
    const editor = editorRef.current;
    if (!editor || !formRef.current || !contentFieldRef.current) {
      setSaveStatus('error');
      setStatusMessage(
        '保存未就绪：' +
          (!editorInstance ? '编辑器实例缺失 ' : '') +
          (!formRef.current ? '表单引用缺失 ' : '') +
          (!contentFieldRef.current ? '内容字段缺失' : '')
      );
      return;
    }
    if (!title.trim()) {
      setSaveStatus('error');
      setStatusMessage('请填写标题');
      document.getElementById('kb-title')?.focus();
      return;
    }
    if (!categoryId) {
      setSaveStatus('error');
      setStatusMessage('请选择目录');
      document.getElementById('kb-category')?.focus();
      return;
    }
    setIsSaving(true);
    setSaveStatus('saving');
    setStatusMessage('正在保存...');
    try {
      const markdown = await editor.blocksToMarkdownLossy(editor.document);
      contentFieldRef.current.value = markdown;
      const formData = new FormData(formRef.current);
      formData.set('device_token', getDeviceToken());
      if (baseUpdatedAtRef.current) {
        formData.set('base_updated_at', baseUpdatedAtRef.current);
      }
      if (options?.force) {
        formData.set('force', '1');
      }
      const data = await saveDoc(saveUrl, init.csrfToken, formData);
      if (data.updated_at) baseUpdatedAtRef.current = data.updated_at;
      setSaveConflict(null);
      setSaveStatus('saved');
      setStatusMessage(`已保存 ${new Date().toLocaleTimeString()}`);
      setDirty(false);
      clearLocalDraft();
      // 新建文档首次保存：切换为编辑模式，后续保存走 edit 路由
      if (isNewDoc && data.doc_id) {
        setIsNewDoc(false);
        setDocId(data.doc_id);
        if (data.edit_url) setSaveUrl(data.edit_url);
        if (data.autosave_url) setAutoSaveUrl(data.autosave_url);
        if (data.edit_url) window.history.replaceState(null, '', data.edit_url);
      }
      if (!stay) {
        navigatingRef.current = true;
        window.location.href = data.redirect || window.location.href;
        return;
      }
    } catch (e) {
      if (e instanceof SaveConflictError) {
        setSaveStatus('error');
        setStatusMessage('文档已被其他窗口或设备更新，请先处理冲突');
        setSaveConflict({ latestDoc: e.latestDoc });
        return;
      }
      setSaveStatus('error');
      setStatusMessage('保存失败：' + (e instanceof Error ? e.message : String(e)));
    } finally {
      setIsSaving(false);
    }
  }, [editorInstance, title, categoryId, saveUrl, isNewDoc, init.csrfToken, clearLocalDraft]);

  // 版本冲突：恢复对方已保存内容（更新基准版本号，后续保存基于最新版本）
  const handleRestoreVersionConflict = useCallback(async () => {
    const latest = saveConflict?.latestDoc;
    if (!latest) {
      setSaveConflict(null);
      return;
    }
    if (latest.title) setTitle(latest.title);
    const editor = editorRef.current;
    if (editor) {
      try {
        const blocks = await editor.tryParseMarkdownToBlocks(latest.content || '');
        editor.replaceBlocks(editor.document, blocks);
      } catch (e) {
        console.error('恢复最新版本失败:', e);
      }
    }
    baseUpdatedAtRef.current = latest.updated_at || baseUpdatedAtRef.current;
    setSaveConflict(null);
    setDirty(true);
    dirtyRef.current = true;
    setSaveStatus('idle');
    setStatusMessage('已载入对方最新保存的内容，确认后可再次保存');
  }, [saveConflict]);

  // 版本冲突：用户确认保留自己的内容覆盖服务端（带 force=1 显式覆盖）
  const handleForceSaveConflict = useCallback(async () => {
    setSaveConflict(null);
    await handleSave(true, { force: true });
  }, [handleSave]);

  // 发布 / 取消发布：切换状态后保存并留在编辑器
  const handlePublishToggle = useCallback(async () => {
    if (isSaving || !editorInstance) return;
    // Ensure the hidden is_published input is rendered before submitting.
    flushSync(() => setIsPublished(!isPublished));
    await handleSave(true);
  }, [handleSave, isPublished, isSaving, editorInstance]);

  // 恢复草稿：回填标题和正文
  const handleRestoreDraft = useCallback(async () => {
    if (!draft) return;
    if (draft.title) {
      setTitle(draft.title);
    }
    const editor = editorRef.current;
    if (editor && draft.content) {
      try {
        const blocks = await editor.tryParseMarkdownToBlocks(draft.content);
        editor.replaceBlocks(editor.document, blocks);
      } catch (e) {
        console.error('恢复草稿失败:', e);
      }
    }
    handleDirty();
    dismissDraft();
  }, [draft, handleDirty, dismissDraft]);

  // 冲突处理：把被覆盖的其他设备内容恢复到编辑器（可在下次保存前检查/合并）
  const handleRestoreConflict = useCallback(async () => {
    if (!conflict) return;
    if (conflict.title) {
      setTitle(conflict.title);
    }
    const editor = editorRef.current;
    if (editor && typeof conflict.content === 'string') {
      try {
        const blocks = await editor.tryParseMarkdownToBlocks(conflict.content);
        editor.replaceBlocks(editor.document, blocks);
      } catch (e) {
        console.error('恢复冲突内容失败:', e);
      }
    }
    dismissConflict();
    handleDirty();
  }, [conflict, dismissConflict, handleDirty]);

  // Expose save handler for automated end-to-end tests.
  useEffect(() => {
    editorRef.current = editorInstance;
  }, [editorInstance]);
  useEffect(() => {
    // 仅开发环境 / E2E 暴露保存钩子（生产包不再挂全局调试钩子）
    if (!import.meta.env.DEV && !(window as any).__KB_E2E__) return;
    (window as any).__KB_SAVE__ = () => handleSave(true);
  }, [handleSave]);

  // 未保存修改时离开页面前提醒
  useEffect(() => {
    dirtyRef.current = dirty;
  }, [dirty]);
  useEffect(() => {
    const handler = (e: BeforeUnloadEvent) => {
      if (dirtyRef.current && !navigatingRef.current) {
        e.preventDefault();
        e.returnValue = '';
      }
    };
    window.addEventListener('beforeunload', handler);
    return () => window.removeEventListener('beforeunload', handler);
  }, []);

  const saveButtonLabel = isSaving
    ? '保存中...'
    : editorInstance
    ? '保存'
    : '编辑器加载中...';

  return (
    <div className="kb-editor-layout">
      <main className="kb-editor-main">
        {saveConflict && (
          <div className="kb-draft-banner kb-conflict-banner" data-testid="kb-save-conflict-banner">
            <span>
              <strong>检测到版本冲突</strong>：这篇文档刚被其他窗口或设备保存了新版本，直接覆盖会丢失对方的修改。
              {saveConflict.latestDoc?.content ? (
                <div style={{ fontSize: '0.8rem', opacity: 0.8 }}>
                  {saveConflict.latestDoc.content.slice(0, 160)}
                </div>
              ) : null}
            </span>
            <button
              type="button"
              className="btn btn-primary"
              data-testid="restore-version-conflict"
              onClick={handleRestoreVersionConflict}
            >
              恢复对方最新版本
            </button>
            <button
              type="button"
              className="btn"
              data-testid="force-save-conflict"
              onClick={handleForceSaveConflict}
            >
              保留我的并覆盖保存
            </button>
          </div>
        )}
        {conflict && (
          <div className="kb-draft-banner kb-conflict-banner">
            <span>
              检测到其他设备
              {conflict.device_info ? `（${conflict.device_info}）` : ''}
              的未保存修改，当前内容可能与之不同（尚未写入正文）。
              {conflict.title ? <div><strong>{conflict.title}</strong></div> : null}
              {conflict.content ? <div style={{ fontSize: '0.8rem', opacity: 0.8 }}>{conflict.content.slice(0, 160)}</div> : null}
            </span>
            <button type="button" className="btn btn-primary" onClick={handleRestoreConflict}>
              载入对方内容
            </button>
            <button type="button" className="btn" onClick={dismissConflict}>
              保留我的
            </button>
          </div>
        )}
        {draft && (
          <div className="kb-draft-banner">
            <span>
              检测到{draft.saved_at ? ` ${new Date(draft.saved_at).toLocaleString()} ` : ''}的
              {draft.source === 'local' ? '本机' : '另一设备/标签页'}未保存修改
              {draft.title ? <div><strong>{draft.title}</strong></div> : null}
              {draft.content ? <div style={{ fontSize: '0.8rem', opacity: 0.8 }}>{draft.content.slice(0, 160)}</div> : null}
            </span>
            <button type="button" className="btn btn-primary" onClick={handleRestoreDraft}>
              恢复到编辑框
            </button>
            <button type="button" className="btn" onClick={dismissDraft}>
              忽略
            </button>
          </div>
        )}
        <form
          ref={formRef}
          method="POST"
          action={saveUrl}
          className="kb-editor-form"
          onSubmit={(e) => e.preventDefault()}
        >
          <input type="hidden" name="csrf_token" value={init.csrfToken} />
          <input type="hidden" name="content" ref={contentFieldRef} />
          {isPublished && <input type="hidden" name="is_published" value="1" />}

          <div className="kb-form-row">
            <div className="kb-form-group kb-form-group-wide">
              <label htmlFor="kb-title">标题</label>
              <input
                id="kb-title"
                name="title"
                type="text"
                required
                value={title}
                onChange={(e) => {
                  setTitle(e.target.value);
                  handleDirty();
                }}
                placeholder="输入文档标题"
              />
            </div>
          </div>

          <div className="kb-form-row kb-form-row-3">
            <div className="kb-form-group">
              <label htmlFor="kb-category">目录</label>
              <select
                id="kb-category"
                name="category_id"
                required
                value={categoryId}
                onChange={(e) => {
                  setCategoryId(e.target.value ? Number(e.target.value) : '');
                  handleDirty();
                }}
              >
                <option value="">请选择目录</option>
                {init.treeFlattened.map((cat) => (
                  <option key={cat.id} value={cat.id}>
                    {cat.indent}{cat.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="kb-form-group">
              <label htmlFor="kb-tags">标签（逗号分隔）</label>
              <input
                id="kb-tags"
                name="tags"
                type="text"
                value={tags}
                onChange={(e) => {
                  setTags(e.target.value);
                  handleDirty();
                }}
              />
            </div>
            <div className="kb-form-group kb-form-group-narrow">
              <label htmlFor="kb-sort">排序</label>
              <input
                id="kb-sort"
                name="sort_order"
                type="number"
                min={0}
                value={sortOrder}
                onChange={(e) => {
                  setSortOrder(Number(e.target.value));
                  handleDirty();
                }}
              />
            </div>
          </div>
        </form>

        <div className="kb-editor-canvas">
          <KbBlockNoteEditor
            initialMarkdown={init.doc?.content || ''}
            uploadImageUrl={init.uploadImageUrl}
            csrfToken={init.csrfToken}
            onReady={(editor) => {
              setEditorInstance(editor);
            }}
            onChange={handleEditorChange}
          />
        </div>

        <div className="kb-editor-footer-actions">
          <div className={`kb-save-status kb-status-${saveStatus}`} role="status" aria-live="polite">
            <span className="kb-status-dot" />
            <span>{statusMessage}</span>
            {draftInfo && <span className="kb-draft-hint">{draftInfo}</span>}
          </div>
          <div className="kb-editor-actions">
            {!init.isNew && init.previewUrl && (
              <details className="kb-editor-more-actions">
                <summary className="btn btn-secondary">更多</summary>
                <div className="kb-editor-more-menu">
                  <a href={init.previewUrl} className="btn" target="_blank" rel="noreferrer">
                    预览文档
                  </a>
                </div>
              </details>
            )}
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => handleSave(false)}
              disabled={isSaving || !editorInstance}
            >
              保存并查看
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={handlePublishToggle}
              disabled={isSaving || !editorInstance}
            >
              {isPublished ? '取消发布' : '发布'}
            </button>
            <button
              type="button"
              data-testid="kb-save-btn"
              className="btn btn-primary"
              onClick={() => handleSave(true)}
              disabled={isSaving || !editorInstance}
            >
              {saveButtonLabel}
            </button>
          </div>
        </div>

        <section className="kb-ai-bottom-panel" aria-label="AI 写作副驾驶">
          <AiPanel
            editor={editorInstance}
            title={title}
            csrfToken={init.csrfToken}
            aiOrganizeUrl={init.aiOrganizeUrl}
            aiSummaryUrl={init.aiSummaryUrl}
            aiContinueUrl={init.aiContinueUrl}
            aiRecommendUrl={init.aiRecommendUrl}
            tree={init.tree}
            onTitleChange={setTitle}
            onTagsChange={setTags}
            onCategoryChange={setCategoryId}
            onDirty={handleDirty}
            aiEnabled={aiEnabled}
            aiConfigured={aiConfigured}
            docId={docId ?? null}
            categoryId={categoryId}
            currentTags={tags}
          />
        </section>
      </main>

      <div className="kb-editor-right">
        <aside className="kb-editor-sidebar">
          <div className="kb-panel-tabs">
            <button
              type="button"
              className={activePanel === 'toc' ? 'active' : ''}
              onClick={() => setActivePanel('toc')}
            >
              大纲
            </button>
            <button
              type="button"
              className={activePanel === 'meta' ? 'active' : ''}
              onClick={() => setActivePanel('meta')}
            >
              信息
            </button>
            <button
              type="button"
              className={activePanel === 'related' ? 'active' : ''}
              onClick={() => setActivePanel('related')}
            >
              相关
            </button>
          </div>
          <div className="kb-panel-content">
            {activePanel === 'toc' && <TocPanel editor={editorInstance} />}
            {activePanel === 'meta' && (
              <MetaPanel
                title={title}
                tags={tags}
                categoryId={categoryId}
                treeFlattened={init.treeFlattened}
                isPublished={isPublished}
                doc={init.doc}
              />
            )}
            {activePanel === 'related' && (
              <RelatedPanel
                editor={editorInstance}
                csrfToken={init.csrfToken}
                relatedUrl={init.relatedUrl}
                excludeId={docId}
              />
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}
