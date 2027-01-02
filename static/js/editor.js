document.addEventListener('DOMContentLoaded', function () {
    console.log('[Quill] DOMContentLoaded fired');
    console.log('[Quill] Quill is available:', typeof Quill !== 'undefined');
    const textarea = document.getElementById('content');
    console.log('[Quill] Textarea found:', !!textarea);
    if (textarea) {
        console.log('[Quill] Initializing Quill editor...');
        textarea.style.display = 'none';
        let sourceMode = false;
        console.log('[Quill] Original textarea hidden');
        const editorContainer = document.createElement('div');
        editorContainer.id = 'quill-editor';
        editorContainer.style.minHeight = '400px';
        textarea.parentNode.insertBefore(editorContainer, textarea.nextSibling);
        console.log('[Quill] Editor container created');
        const csrfToken = document.querySelector('meta[name="csrf_token"]')
            ? document.querySelector('meta[name="csrf_token"]').getAttribute('content')
            : '';
        console.log('[Quill] Creating Quill instance...');
        let quill;
        try {
            // Custom indent format: use inline style so mobile/desktop readers respect it.
            const IndentStyle = Quill.import('formats/indent');
            if (IndentStyle && typeof IndentStyle.tagName !== 'undefined') {
                IndentStyle.whitelist = [1, 2, 3, 4, 5, 6, 7, 8];
            }
            quill = new Quill('#quill-editor', {
                theme: 'snow',
                placeholder: '开始写作...\n\n支持富文本粘贴，可直接从其他网站复制文章内容',
                modules: {
                    toolbar: {
                        container: [
                            [{ 'header': [1, 2, 3, false] }],
                            ['bold', 'italic', 'underline', 'strike'],
                            [{ 'list': 'ordered' }, { 'list': 'bullet' }],
                            ['blockquote', 'code-block'],
                            ['link', 'image'],
                            ['clean']
                        ],
                        handlers: {
                            image: function () {
                                document.getElementById('imageUpload').click();
                            }
                        }
                    },
                    clipboard: { matchVisual: false }
                }
            });
            console.log('[Quill] Quill instance created successfully!');
        } catch (e) {
            console.error('[Quill] Error creating Quill:', e);
            return;
        }
        // Quill 2.x 建议经 clipboard 转换后 setContents，直接改 root.innerHTML 不会同步内部文档模型。
        function setQuillHtml(html) {
            var content = html || '';
            if (!content) {
                quill.setContents([], 'silent');
                return;
            }
            try {
                var delta = quill.clipboard.convert({ html: content, text: '' });
                quill.setContents(delta, 'silent');
            } catch (e) {
                console.warn('[Quill] setQuillHtml fallback to innerHTML:', e);
                quill.root.innerHTML = content;
            }
        }
        window.setQuillHtml = setQuillHtml;
        if (textarea.value) {
            setQuillHtml(textarea.value);
        }
        quill.root.addEventListener('paste', function (e) {
            var html = e.clipboardData.getData('text/html');
            if (html && html.length > 100000) {
                e.preventDefault();
                var range = quill.getSelection(true);
                if (range) {
                    quill.insertText(range.index, e.clipboardData.getData('text/plain') || '');
                }
            }
        });
        var textChangeTimer;
        quill.on('text-change', function () {
            clearTimeout(textChangeTimer);
            textChangeTimer = setTimeout(function () {
                textarea.value = quill.root.innerHTML;
                window.dispatchEvent(new CustomEvent('editor:content-change', {
                    detail: { html: quill.root.innerHTML, text: quill.getText().trim() }
                }));
            }, 50);
        });
        const saveStatus = document.getElementById('saveStatus');
        const form = document.getElementById('editorForm');

        function setSubmitBusy(busy, submitter) {
            form.querySelectorAll('button[type="submit"], #publishToggle').forEach(function (btn) {
                btn.disabled = busy;
            });
            if (!submitter) return;
            if (busy) {
                submitter.dataset.originalText = submitter.textContent;
                submitter.textContent = '保存中...';
            } else if (submitter.dataset.originalText) {
                submitter.textContent = submitter.dataset.originalText;
                delete submitter.dataset.originalText;
            }
        }

        // 保存与发布分开处理：保存留在编辑器，发布才跳转到文章页
        let submitIntent = 'save';

        function toast(message, type) {
            if (typeof window.showAppToast === 'function') {
                window.showAppToast(message, type || 'success');
            }
        }

        // 保存成功后留在当前页：新文章把地址切到编辑页，避免下次保存又新建一篇
        function stayAfterSave(data) {
            if (window.draftSync) {
                window.draftSync.clearDraftCache();
                window.draftSync.cleanupServerDraft();
            }

            if (data.post_id) {
                var editUrl = '/admin/edit/' + data.post_id;
                if (!form.dataset.postId) {
                    form.dataset.postId = String(data.post_id);
                    form.setAttribute('action', editUrl);
                    if (window.history && window.history.replaceState) {
                        window.history.replaceState({ postId: data.post_id }, '', editUrl);
                    }
                    if (window.draftSync) {
                        window.draftSync.postId = Number(data.post_id);
                    }
                    var heading = document.querySelector('.admin-editor > h2');
                    if (heading) heading.textContent = '编辑文章';
                }
            }

            if (window.draftSync && typeof window.draftSync.emitStatus === 'function') {
                window.draftSync.emitStatus('saved', '已保存');
            }
            toast(data.is_published ? '已保存，文章保持发布状态' : '草稿已保存');
        }

        // 用 fetch 提交：只有服务端确认保存成功后才清理草稿，失败时草稿仍在
        function submitWithFetch(submitter, intent) {
            setSubmitBusy(true, submitter);
            AppHttp.request(form.action, {
                method: 'POST',
                headers: { 'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json' },
                body: new FormData(form),
                credentials: 'same-origin',
                // 失败时要把服务端返回的错误正文转成提示，所以自己处理状态码
                acceptErrors: true,
                silent: true
            }).then(function (response) {
                return response.text().then(function (text) {
                    var data = null;
                    try { data = JSON.parse(text); } catch (error) { data = null; }
                    return { ok: response.ok, status: response.status, data: data };
                });
            }).then(function (result) {
                if (result.data && result.data.success) {
                    if (intent === 'publish') {
                        if (window.draftSync) {
                            window.draftSync.clearDraftCache();
                            window.draftSync.cleanupServerDraft();
                        }
                        window.location.href = result.data.redirect || '/admin';
                        return;
                    }
                    stayAfterSave(result.data);
                    setSubmitBusy(false, submitter);
                    return;
                }
                var message = (result.data && (result.data.error || result.data.message)) ||
                    '保存失败，请稍后重试';
                if (result.status === 401 || result.status === 403) {
                    message = '登录状态已失效，请重新登录后再保存';
                }
                if (typeof window.showAppToast === 'function') {
                    window.showAppToast(message, 'error');
                }
                setSubmitBusy(false, submitter);
            }).catch(function () {
                if (typeof window.showAppToast === 'function') {
                    window.showAppToast('网络错误，文章未保存；草稿已保留', 'error');
                }
                setSubmitBusy(false, submitter);
            });
        }

        if (form) {
            form.addEventListener('submit', function (e) {
                syncTextareaFromQuill();
                var submitter = e.submitter || null;
                var action = submitter && submitter.hasAttribute('formaction')
                    ? submitter.formAction
                    : form.action;
                // “取消发布”保留原生提交（带浏览器确认），这里只接管保存/更新/发布
                if (action && action.indexOf('/unpublish') !== -1) return;
                e.preventDefault();
                var intent = submitIntent;
                submitIntent = 'save';
                submitWithFetch(submitter, intent);
            });
        }
        let lastSelectionIndex = Math.max(0, quill.getLength() - 1);
        quill.on('selection-change', function (range) {
            if (range && typeof range.index === 'number') lastSelectionIndex = range.index;
        });
        quill.on('text-change', function () {
            lastSelectionIndex = Math.min(lastSelectionIndex, Math.max(0, quill.getLength() - 1));
        });

        function computeDropInsertIndex(clientX, clientY) {
            try {
                var range = document.caretRangeFromPoint && document.caretRangeFromPoint(clientX, clientY);
                if (range && range.startContainer && quill.root.contains(range.startContainer)) {
                    var node = range.startContainer;
                    var blockEl = (node.nodeType === 3 ? node.parentElement : node);
                    while (blockEl && blockEl.parentNode !== quill.root && blockEl !== quill.root) {
                        if (blockEl.matches && blockEl.matches('li, blockquote, pre')) break;
                        blockEl = blockEl.parentElement;
                    }
                    if (blockEl && blockEl !== quill.root) {
                        var blot = Quill.find(blockEl);
                        if (blot) {
                            var r = document.createRange();
                            r.selectNodeContents(blockEl);
                            r.setEnd(node, range.startOffset);
                            var charOffset = r.toString().length;
                            return Math.max(0, Math.min(quill.getIndex(blot) + charOffset, quill.getLength() - 1));
                        }
                    }
                }
            } catch (err) { /* 回退到块边界 */ }
            try {
                var target = document.elementFromPoint && document.elementFromPoint(clientX, clientY);
                var el = target && target.closest ? target.closest('p, h1, h2, h3, li, blockquote, pre, figure') : null;
                if (el && quill.root.contains(el) && typeof Quill !== 'undefined') {
                    var b = Quill.find(el);
                    if (b) {
                        var idx = quill.getIndex(b);
                        var rect = el.getBoundingClientRect();
                        return (rect.height > 0 && clientY > rect.top + rect.height / 2)
                            ? Math.min(idx + b.length(), Math.max(0, quill.getLength() - 1)) : idx;
                    }
                }
            } catch (err) { /* 回退到最后光标 */ }
            return null;
        }

        async function uploadImagesAtIndex(filesInput, explicitIndex) {
            const files = Array.from(filesInput || []);
            if (!files.length) return;
            const invalid = files.find(file => !file.type.startsWith('image/') || file.size > 50 * 1024 * 1024);
            if (invalid) {
                if (saveStatus) {
                    saveStatus.textContent = invalid.type.startsWith('image/')
                        ? `图片过大：${invalid.name}（最大 50MB）`
                        : `不支持的文件类型：${invalid.name}`;
                    saveStatus.className = 'save-status error';
                }
                return;
            }
            const totalFiles = files.length;
            let uploadedCount = 0;
            let successCount = 0;
            let failedCount = 0;
            const failedFiles = [];
            const range = quill.getSelection();
            let insertIndex = (typeof explicitIndex === 'number' && isFinite(explicitIndex))
                ? explicitIndex
                : (range && typeof range.index === 'number' ? range.index : lastSelectionIndex);
            insertIndex = Math.max(0, Math.min(insertIndex, quill.getLength()));
            for (let i = 0; i < totalFiles; i++) {
                const file = files[i];
                uploadedCount++;
                try {
                    if (saveStatus) {
                        saveStatus.textContent = `正在上传第 ${uploadedCount}/${totalFiles}张图片...`;
                        saveStatus.className = 'save-status saving';
                    }
                    const formData = new FormData();
                    formData.append('file', file);
                    formData.append('csrf_token', csrfToken);
                    const data = await AppHttp.json('/admin/upload', {
                        method: 'POST',
                        headers: { 'X-CSRFToken': csrfToken },
                        body: formData,
                        silent: true
                    });
                    if (data.success) {
                        quill.insertEmbed(insertIndex, 'image', data.url);
                        quill.insertText(insertIndex + 1, '\n');
                        insertIndex += 2;
                        successCount++;
                        window.dispatchEvent(new CustomEvent('editor:images-updated'));
                        if (data.optimization_id) {
                            pollImageOptimization(data.optimization_id, data.url, insertIndex - 2);
                        }
                    } else {
                        failedCount++;
                        failedFiles.push(`${file.name}:${data.error}`);
                    }
                    if (saveStatus) {
                        saveStatus.textContent = `上传中 ${uploadedCount}/${totalFiles}(成功:${successCount},失败:${failedCount})`;
                    }
                } catch (error) {
                    failedCount++;
                    failedFiles.push(`${file.name}:${error.message}`);
                    console.error('Upload error:', error);
                }
            }
            lastSelectionIndex = insertIndex;
            if (saveStatus) {
                if (failedCount === 0) {
                    saveStatus.textContent = `✅ 成功上传 ${successCount}张图片！`;
                    saveStatus.className = 'save-status saved';
                    setTimeout(() => { saveStatus.textContent = ''; saveStatus.className = 'save-status'; }, 3000);
                } else if (successCount === 0) {
                    saveStatus.textContent = `❌ 上传失败:${failedFiles[0]}`;
                    saveStatus.className = 'save-status error';
                    setTimeout(() => { saveStatus.textContent = ''; saveStatus.className = 'save-status'; }, 5000);
                } else {
                    saveStatus.textContent = `⚠️ 部分成功:${successCount}张成功,${failedCount}张失败`;
                    saveStatus.className = 'save-status saved';
                    setTimeout(() => { saveStatus.textContent = ''; saveStatus.className = 'save-status'; }, 4000);
                }
            }
            window.dispatchEvent(new CustomEvent('editor:images-updated'));
        }

        const imageUpload = document.getElementById('imageUpload');
        if (imageUpload) {
            imageUpload.addEventListener('change', async function (e) {
                const files = Array.from(e.target.files || []);
                e.target.value = '';
                await uploadImagesAtIndex(files, null);
            });

            quill.root.addEventListener('dragover', function (e) {
                if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files')) {
                    e.preventDefault();
                    if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
                }
            });
            quill.root.addEventListener('drop', function (e) {
                if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
                    e.preventDefault();
                    e.stopPropagation();
                    const files = Array.from(e.dataTransfer.files);
                    const dropIdx = computeDropInsertIndex(e.clientX, e.clientY);
                    uploadImagesAtIndex(files, dropIdx);
                }
            });
            quill.root.addEventListener('paste', function (e) {
                const items = Array.from((e.clipboardData && e.clipboardData.items) || [])
                    .filter(item => item.type && item.type.indexOf('image/') === 0);
                if (!items.length) return;
                e.preventDefault();
                uploadImagesAtIndex(items.map(item => item.getAsFile()).filter(Boolean), null);
            }, true);
        }
        const publishToggle = document.getElementById('publishToggle');
        const isPublishedCheckbox = document.getElementById('is_published');
        window.togglePublish = function () {
            if (publishToggle && isPublishedCheckbox) {
                // 空正文直接给出提示，而不是被浏览器静默拦在表单校验里
                const bodyText = (quill && contentFormat === 'html' && !sourceMode)
                    ? quill.getText().trim()
                    : (textarea.value || '').replace(/<[^>]+>/g, ' ').trim();
                if (!bodyText) {
                    if (typeof window.showAppToast === 'function') {
                        window.showAppToast('请先写点内容再发布', 'error');
                    }
                    if (quill && quill.focus) { quill.focus(); } else { textarea.focus(); }
                    return;
                }
                const scheduleInput = document.getElementById('publish_at');
                const when = scheduleInput && scheduleInput.value ? `\n定时发布时间：${scheduleInput.value.replace('T', ' ')}` : '\n发布后可在编辑页取消发布。';
                if (!window.confirm('确认发布这篇文章？' + when)) return;
                syncTextareaFromQuill();
                isPublishedCheckbox.checked = true;
                submitIntent = 'publish';
                setTimeout(function () {
                    if (form.requestSubmit) {
                        form.requestSubmit();
                    } else {
                        var saveBtn = form.querySelector('button[type="submit"]');
                        if (saveBtn) {
                            saveBtn.click();
                        } else {
                            form.submit();
                        }
                    }
                }, 100);
            }
        };
        window.quill = quill;
        window.insertEditorHtml = function (html, index = null) {
            if (typeof window.isVisualRichTextMode === 'function' &&
                !window.isVisualRichTextMode() &&
                typeof window.insertEditorContent === 'function') {
                window.insertEditorContent(html, index === 0 ? 'prepend' : 'append');
                return;
            }
            const range = quill.getSelection(true);
            const insertIndex = Number.isInteger(index) ? index : (range ? range.index : quill.getLength());
            quill.clipboard.dangerouslyPasteHTML(insertIndex, html);
            textarea.value = quill.root.innerHTML;
            window.dispatchEvent(new CustomEvent('editor:content-change', {
                detail: { html: quill.root.innerHTML, text: quill.getText().trim() }
            }));
            window.dispatchEvent(new CustomEvent('editor:images-updated'));
        };

        // ---- 内容格式：富文本(HTML) / Markdown / HTML 源码 ----
        // 富文本与 HTML 源码共用 content_format='html'；Markdown 存 markdown。
        const toggleSourceBtn = document.getElementById('toggleSourceBtn');
        const contentFormatSelect = document.getElementById('contentFormat');
        const markdownPreview = document.getElementById('markdownPreview');
        const markdownHelpBar = document.getElementById('markdownHelpBar');
        const markdownHelpWrap = document.getElementById('markdownHelp');
        const markdownHelpBtn = document.getElementById('markdownHelpBtn');
        const markdownHelpPanel = document.getElementById('markdownHelpPanel');
        let closeMarkdownHelp = null;
        let contentFormat = contentFormatSelect ? contentFormatSelect.value : 'html';
        let previewTimer = null;
        let sourcePreviewVisible = false;

        // 仅在“富文本可视化”状态下把 Quill 内容写回 textarea（提交/草稿用）
        function syncTextareaFromQuill() {
            if (contentFormat === 'html' && !sourceMode) {
                textarea.value = quill.root.innerHTML;
            }
        }

        function dispatchContentChange() {
            window.dispatchEvent(new CustomEvent('editor:content-change', {
                detail: { html: textarea.value, text: (quill && contentFormat === 'html' && !sourceMode)
                    ? quill.getText().trim()
                    : textarea.value.replace(/<[^>]+>/g, ' ') }
            }));
        }

        // 统一编辑器正文读取入口：Markdown 或 HTML 源码模式下 Quill 只是被 CSS 隐藏，
        // 必须读 textarea；只有富文本可视化模式才读 Quill。
        function getEditorSnapshot() {
            const format = contentFormat === 'markdown' ? 'markdown' : 'html';
            const isVisual = !!(quill && contentFormat === 'html' && !sourceMode);
            const raw = isVisual ? quill.root.innerHTML : (textarea.value || '');
            const text = isVisual
                ? quill.getText().trim()
                : (format === 'html' ? raw.replace(/<[^>]+>/g, ' ') : raw).trim();
            let selectionText = '';
            if (isVisual) {
                try {
                    const sel = quill.getSelection(false);
                    if (sel && sel.length > 0) selectionText = quill.getText(sel.index, sel.length).trim();
                } catch (e) { /* 无选区时忽略 */ }
            } else if (typeof textarea.selectionStart === 'number' &&
                       textarea.selectionEnd > textarea.selectionStart) {
                selectionText = raw.slice(textarea.selectionStart, textarea.selectionEnd).trim();
            }
            return {
                content_format: format,
                is_visual: isVisual,
                raw: raw,
                html: isVisual ? raw : '',
                text: text,
                selection_text: selectionText
            };
        }
        window.getEditorContent = getEditorSnapshot;
        window.isVisualRichTextMode = function () {
            return !!(quill && contentFormat === 'html' && !sourceMode);
        };

        function insertIntoActiveEditor(content, position) {
            const pos = position || 'append';
            if (!getEditorSnapshot().is_visual) {
                const cur = textarea.value || '';
                if (pos === 'prepend') {
                    textarea.value = content + (cur ? '\n\n' + cur : '');
                } else {
                    textarea.value = cur ? cur.replace(/\s+$/, '') + '\n\n' + content : content;
                }
                textarea.dispatchEvent(new Event('input', { bubbles: true }));
                dispatchContentChange();
                return;
            }
            const length = quill.getLength();
            const idx = pos === 'prepend' ? 0 : Math.max(0, length - 1);
            quill.clipboard.dangerouslyPasteHTML(idx, content);
            textarea.value = quill.root.innerHTML;
            window.dispatchEvent(new CustomEvent('editor:content-change', {
                detail: { html: quill.root.innerHTML, text: quill.getText().trim() }
            }));
            window.dispatchEvent(new CustomEvent('editor:images-updated'));
        }
        window.insertEditorContent = insertIntoActiveEditor;

        function renderEditorPreviewBlocks(blocks) {
            if (!markdownPreview) return;
            markdownPreview.textContent = '';
            (blocks || []).forEach(function (b) {
                var wrap = document.createElement('div');
                wrap.className = 'preview-block';
                wrap.setAttribute('data-block-index', String(b.index));
                wrap.innerHTML = b.html || '';
                markdownPreview.appendChild(wrap);
            });
            window.dispatchEvent(new CustomEvent('editor:preview-blocks-rendered', {
                detail: { blocks: blocks || [] }
            }));
        }
        window.renderEditorPreviewBlocks = renderEditorPreviewBlocks;

        function updateMarkdownPreview() {
            var wantSourcePreview = contentFormat === 'html' && sourceMode && sourcePreviewVisible;
            if (!markdownPreview || (contentFormat !== 'markdown' && !wantSourcePreview)) return;
            var fmt = contentFormat === 'markdown' ? 'markdown' : 'html';
            clearTimeout(previewTimer);
            previewTimer = setTimeout(function () {
                AppHttp.json('/admin/preview-blocks', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
                    body: JSON.stringify({ content: textarea.value, content_format: fmt }),
                    silent: true
                }).then(function (data) {
                    if (data && data.success && data.blocks) {
                        renderEditorPreviewBlocks(data.blocks);
                    }
                }).catch(function () { /* 预览失败不影响编辑 */ });
            }, 400);
        }

        window.toggleEditorSourcePreview = function (on) {
            sourcePreviewVisible = !!on;
            renderFormatUI();
            if (sourcePreviewVisible) updateMarkdownPreview();
        };

        function renderFormatUI() {
            if (markdownHelpBar) {
                markdownHelpBar.hidden = contentFormat !== 'markdown';
                if (markdownHelpBar.hidden && closeMarkdownHelp) closeMarkdownHelp();
            }
            if (contentFormat === 'markdown') {
                editorContainer.style.display = 'none';
                textarea.style.display = 'block';
                textarea.classList.add('markdown-mode');
                textarea.classList.remove('source-mode');
                if (markdownPreview) markdownPreview.hidden = false;
                if (toggleSourceBtn) toggleSourceBtn.style.display = 'none';
                updateMarkdownPreview();
                return;
            }
            if (markdownPreview) markdownPreview.hidden = !(sourceMode && sourcePreviewVisible);
            textarea.classList.remove('markdown-mode');
            if (toggleSourceBtn) toggleSourceBtn.style.display = '';
            if (sourceMode) {
                editorContainer.style.display = 'none';
                textarea.style.display = 'block';
                textarea.classList.add('source-mode');
            } else {
                editorContainer.style.display = '';
                textarea.style.display = 'none';
                textarea.classList.remove('source-mode');
            }
        }

        function setSourceMode(on) {
            sourceMode = on;
            if (on) {
                textarea.value = quill.root.innerHTML;
            } else {
                setQuillHtml(textarea.value);
                dispatchContentChange();
                window.dispatchEvent(new CustomEvent('editor:images-updated'));
            }
            renderFormatUI();
            if (toggleSourceBtn) {
                toggleSourceBtn.textContent = on ? '可视化' : '源码';
                toggleSourceBtn.classList.toggle('is-active', on);
                toggleSourceBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
            }
        }

        async function switchContentFormat(nextFormat) {
            if (nextFormat === contentFormat) return;
            // 收集当前内容
            syncTextareaFromQuill();
            const current = textarea.value || '';
            const hasContent = current.trim().length > 0 || quill.getText().trim().length > 0;
            if (hasContent) {
                const label = nextFormat === 'markdown' ? 'Markdown' : '富文本（HTML）';
                if (!window.confirm('切换到 ' + label + ' 会转换当前正文，是否继续？')) {
                    if (contentFormatSelect) contentFormatSelect.value = contentFormat;
                    return;
                }
                try {
                    const data = await AppHttp.json('/admin/convert-format', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
                        body: JSON.stringify({ content: current, to: nextFormat }),
                        silent: true
                    });
                    if (data && data.success) textarea.value = data.content;
                } catch (e) {
                    console.warn('[Format] 转换失败，保留原内容:', e);
                }
            }
            contentFormat = nextFormat;
            if (nextFormat === 'html') {
                setQuillHtml(textarea.value);
            }
            setSourceMode(false);
            if (contentFormatSelect) contentFormatSelect.value = contentFormat;
            dispatchContentChange();
        }

        if (toggleSourceBtn) {
            toggleSourceBtn.addEventListener('click', function () {
                setSourceMode(!sourceMode);
            });
        }
        if (contentFormatSelect) {
            contentFormatSelect.addEventListener('change', function (e) {
                switchContentFormat(e.target.value);
            });
        }
        if (markdownHelpWrap && markdownHelpBtn && markdownHelpPanel) {
            let helpPinned = false;
            let helpCloseTimer = null;
            const setHelpOpen = function (open) {
                markdownHelpPanel.hidden = !open;
                markdownHelpWrap.classList.toggle('is-open', open);
                markdownHelpBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
            };
            const openHelpFromHover = function () {
                clearTimeout(helpCloseTimer);
                setHelpOpen(true);
            };
            closeMarkdownHelp = function () {
                clearTimeout(helpCloseTimer);
                helpPinned = false;
                setHelpOpen(false);
            };
            markdownHelpWrap.addEventListener('mouseenter', openHelpFromHover);
            markdownHelpWrap.addEventListener('mouseleave', function () {
                clearTimeout(helpCloseTimer);
                helpCloseTimer = setTimeout(function () {
                    if (!helpPinned && !markdownHelpWrap.contains(document.activeElement)) setHelpOpen(false);
                }, 120);
            });
            markdownHelpBtn.addEventListener('focus', openHelpFromHover);
            markdownHelpWrap.addEventListener('focusout', function (e) {
                if (!markdownHelpWrap.contains(e.relatedTarget) && !helpPinned) setHelpOpen(false);
            });
            markdownHelpBtn.addEventListener('click', function () {
                helpPinned = markdownHelpPanel.hidden;
                setHelpOpen(helpPinned);
            });
            document.addEventListener('click', function (e) {
                if (helpPinned && !markdownHelpWrap.contains(e.target)) closeMarkdownHelp();
            });
            document.addEventListener('keydown', function (e) {
                if (e.key === 'Escape' && !markdownHelpPanel.hidden) {
                    const refocus = markdownHelpWrap.contains(document.activeElement);
                    closeMarkdownHelp();
                    if (refocus) {
                        markdownHelpBtn.focus({ preventScroll: true });
                        closeMarkdownHelp();
                    }
                }
            });
        }
        // 源码 / Markdown 模式下实时同步，让草稿/自动保存拿到最新内容。
        textarea.addEventListener('input', function () {
            if (contentFormat === 'markdown') {
                updateMarkdownPreview();
                dispatchContentChange();
                return;
            }
            if (sourceMode) {
                if (sourcePreviewVisible) updateMarkdownPreview();
                dispatchContentChange();
            }
        });

        // 供草稿恢复使用：按草稿的 content_format 正确落到编辑器
        window.applyEditorDraft = function (content, format) {
            if (format !== 'markdown') format = 'html';
            contentFormat = format;
            sourceMode = false;
            if (contentFormatSelect) contentFormatSelect.value = format;
            textarea.value = content || '';
            if (format === 'html') {
                setQuillHtml(content);
            }
            renderFormatUI();
        };

        // 初始按服务端保存的格式渲染
        renderFormatUI();

        // ---- Quick first-line indent helper ----
        // On mobile it's hard to type multiple leading spaces; provide a toolbar button
        // and a Tab shortcut that inserts an inline text-indent style on the current paragraph.
        function applyFirstLineIndent() {
            const range = quill.getSelection(true);
            if (!range) return;
            const [line, offset] = quill.getLine(range.index);
            if (!line) return;
            const lineIndex = quill.getIndex(line);
            const length = line.length();
            // Quill paragraph format is called 'indent'; prefer CSS text-indent via custom format.
            // Instead, wrap the paragraph content in a styled span if not already indented.
            const existingFormat = quill.getFormat(lineIndex, length);
            const currentIndent = existingFormat && existingFormat.indent ? parseInt(existingFormat.indent, 10) : 0;
            const nextIndent = currentIndent + 1;
            // Cap at a reasonable max (each step = 2em)
            if (nextIndent > 4) return;
            quill.formatLine(lineIndex, length, 'indent', nextIndent);
            // Also add inline text-indent for readers/mobile renderers that strip Quill classes.
            const indentStyle = `text-indent:${nextIndent * 2}em`;
            const leafFormats = quill.getFormat(lineIndex, 1);
            if (!leafFormats['indent-style']) {
                // Use a custom blot registered below; fallback to attribute format.
                quill.formatText(lineIndex, Math.max(1, length - 1), 'indent-style', indentStyle, 'user');
            } else {
                quill.formatText(lineIndex, Math.max(1, length - 1), 'indent-style', indentStyle, 'user');
            }
            textarea.value = quill.root.innerHTML;
            window.dispatchEvent(new CustomEvent('editor:content-change', {
                detail: { html: quill.root.innerHTML, text: quill.getText().trim() }
            }));
        }

        // Register a custom inline format that emits text-indent via style attribute.
        const Inline = Quill.import('blots/inline');
        class IndentStyleBlot extends Inline {
            static create(value) {
                const node = super.create();
                node.setAttribute('style', value);
                return node;
            }
            static formats(node) {
                return node.getAttribute('style');
            }
        }
        IndentStyleBlot.blotName = 'indent-style';
        IndentStyleBlot.tagName = 'span';
        Quill.register('formats/indent-style', IndentStyleBlot);

        // Add a toolbar button after Quill renders
        const toolbar = quill.getModule('toolbar');
        if (toolbar && toolbar.container) {
            const indentBtn = document.createElement('button');
            indentBtn.type = 'button';
            indentBtn.className = 'ql-indent-firstline';
            indentBtn.title = '首行缩进';
            indentBtn.innerHTML = '↹';
            indentBtn.addEventListener('click', applyFirstLineIndent);
            toolbar.container.appendChild(indentBtn);

            const mediaBtn = document.createElement('button');
            mediaBtn.type = 'button';
            mediaBtn.className = 'ql-media-library';
            mediaBtn.title = '媒体库';
            mediaBtn.innerHTML = '🖼';
            mediaBtn.addEventListener('click', openMediaLibrary);
            toolbar.container.appendChild(mediaBtn);
        }

        function openMediaLibrary() {
            AppHttp.json('/admin/media/library', { headers: { 'Accept': 'application/json' } })
                .then(data => {
                    if (!data.success) throw new Error(data.error || '加载失败');
                    const overlay = document.createElement('div');
                    overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.55);z-index:10000;display:flex;align-items:center;justify-content:center;padding:20px;';
                    const panel = document.createElement('div');
                    panel.style.cssText = 'background:var(--card-bg,#fff);border-radius:12px;max-width:900px;width:100%;max-height:80vh;overflow:auto;padding:16px;';
                    panel.innerHTML = '<div style="display:flex;gap:10px;justify-content:space-between;align-items:center;margin-bottom:12px;"><strong>媒体库</strong><input type="search" data-media-search placeholder="搜索文件名..." style="flex:1;max-width:240px;padding:6px 8px;border:1px solid var(--border-color);border-radius:6px;"><button type="button" class="btn btn-sm" data-close>关闭</button></div><div data-media-grid style="display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:10px;"></div>';
                    const grid = panel.querySelector('[data-media-grid]');
                    const search = panel.querySelector('[data-media-search]');
                    function renderItems(keyword) {
                        const q = String(keyword || '').toLowerCase();
                        grid.innerHTML = '';
                        const items = data.items.filter(item => !q || item.name.toLowerCase().includes(q));
                        if (!items.length) {
                            grid.innerHTML = '<p style="color:var(--text-secondary);">没有匹配的图片。</p>';
                            return;
                        }
                        items.forEach(item => {
                            const card = document.createElement('div');
                            card.style.cssText = 'border:1px solid var(--border-color,#ddd);border-radius:8px;padding:4px;background:transparent;';
                            card.innerHTML = '<img src="' + item.url + '" alt="' + item.name + '" style="width:100%;height:88px;object-fit:cover;border-radius:6px;display:block;cursor:pointer;" data-insert><div style="font-size:11px;color:var(--text-secondary);margin:4px 0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + item.name + ' · 引用 ' + (item.references || 0) + '</div><div style="display:flex;gap:4px;"><button type="button" class="btn btn-sm" data-insert>插入</button><button type="button" class="btn btn-sm btn-danger" data-delete>删除</button></div>';
                            card.querySelectorAll('[data-insert]').forEach(el => el.addEventListener('click', function () {
                                const range = quill.getSelection(true);
                                const index = range ? range.index : quill.getLength();
                                quill.insertEmbed(index, 'image', item.url);
                                quill.insertText(index + 1, '\n');
                                textarea.value = quill.root.innerHTML;
                                window.dispatchEvent(new CustomEvent('editor:content-change', { detail: { html: quill.root.innerHTML, text: quill.getText().trim() } }));
                                window.dispatchEvent(new CustomEvent('editor:images-updated'));
                                overlay.remove();
                            }));
                            card.querySelector('[data-delete]').addEventListener('click', async function () {
                                if (!window.confirm('确定删除这张图片？')) return;
                                const fd = new FormData();
                                fd.append('name', item.name);
                                fd.append('csrf_token', csrfToken);
                                const resp = await AppHttp.request('/admin/media/library/delete', {
                                    method: 'POST', body: fd, headers: { 'X-CSRFToken': csrfToken },
                                    acceptErrors: true, silent: true
                                });
                                const result = await resp.json().catch(() => ({}));
                                if (!resp.ok || !result.success) {
                                    alert(result.error || '删除失败');
                                    return;
                                }
                                data.items = data.items.filter(x => x.name !== item.name);
                                renderItems(search.value);
                            });
                            grid.appendChild(card);
                        });
                    }
                    renderItems('');
                    search.addEventListener('input', function () { renderItems(this.value); });
                    panel.querySelector('[data-close]').addEventListener('click', () => overlay.remove());
                    overlay.addEventListener('click', e => { if (e.target === overlay) overlay.remove(); });
                    overlay.appendChild(panel);
                    document.body.appendChild(overlay);
                })
                .catch(err => alert('媒体库加载失败：' + err.message));
        }

        // Keyboard shortcut: Tab / Shift+Tab to indent/outdent first line at paragraph start.
        quill.keyboard.addBinding({ key: 'Tab' }, function (range) {
            const [line, offset] = quill.getLine(range.index);
            if (line && offset === 0) {
                applyFirstLineIndent();
                return false;
            }
            return true;
        });
    }

    window.generateAITags = async function () {
        const title = document.getElementById('title')?.value?.trim();
        const tagsInput = document.getElementById('tags');
        const aiGenerateBtn = document.getElementById('aiTagAssistBtn');
        if (!title) {
            showAIStatus('error', '请先输入文章标题');
            return;
        }
        const snap = typeof window.getEditorContent === 'function' ? window.getEditorContent() : null;
        const content = snap ? snap.text : (window.quill ? window.quill.getText().trim() : '');
        if (!window.quill) {
            showAIStatus('error', '编辑器未初始化');
            return;
        }
        if (content.length < 50) {
            showAIStatus('error', '文章内容太少，请至少输入50个字符');
            return;
        }
        const pathParts = window.location.pathname.split('/');
        let postId = pathParts[pathParts.length - 1];
        if (isNaN(parseInt(postId))) {
            postId = null;
        }
        showAIStatus('loading', '🤖 AI正在分析文章内容...');
        if (aiGenerateBtn) {
            aiGenerateBtn.disabled = true;
            aiGenerateBtn.style.opacity = '0.6';
        }
        try {
            if (window.EditorCopilot) {
                const data = await window.EditorCopilot.run({preset: 'tags'});
                const tagList = (data.tags && data.tags.length) ? data.tags : ((data.suggestion && data.suggestion.tags) || []);
                const newTags = tagList.join(', ');
                if (tagsInput && newTags) {
                    const existingTags = tagsInput.value.trim();
                    tagsInput.value = existingTags ? existingTags + ', ' + newTags : newTags;
                }
                showAIStatus('success', newTags ? `✅ 已生成标签：${tagList.join(', ')}` : '副驾驶已给出标签思路');
                if (window.EditorCopilot.renderAssistantTurn) {
                    window.EditorCopilot.renderAssistantTurn(data, {skipCard: true});
                }
                if (window.EditorWorkbench?.updateAiSuggestionState) {
                    window.EditorWorkbench.updateAiSuggestionState('标签已更新');
                }
                if (window.EditorWorkbench?.openPanel) {
                    window.EditorWorkbench.openPanel('ai');
                }
            } else {
                const csrfToken = document.querySelector('meta[name="csrf_token"]')
                    ? document.querySelector('meta[name="csrf_token"]').getAttribute('content')
                    : '';
                const response = await AppHttp.request('/admin/ai/generate-tags', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
                    body: JSON.stringify({ title: title, content: content, post_id: postId }),
                    acceptErrors: true,
                    silent: true
                });
                const data = await response.json().catch(() => ({}));
                if (!response.ok || !data.success) {
                    showAIStatus('error', '❌ ' + (data.error || '生成失败'));
                    return;
                }
                const newTags = data.tags.join(', ');
                if (tagsInput) {
                    const existingTags = tagsInput.value.trim();
                    tagsInput.value = existingTags ? existingTags + ', ' + newTags : newTags;
                }
                showAIStatus('success', `✅ 已生成标签：${data.tags.join(', ')}`);
            }
        } catch (error) {
            showAIStatus('error', '❌ 生成失败: ' + error.message);
        } finally {
            if (aiGenerateBtn) {
                aiGenerateBtn.disabled = false;
                aiGenerateBtn.style.opacity = '1';
            }
        }
    };

    function showAIStatus(type, message) {
        const aiStatus = document.getElementById('aiStatus') || document.getElementById('aiToolsStatus') || document.getElementById('aiOrganizeStatus');
        if (!aiStatus) return;
        aiStatus.className = 'ai-status ' + type;
        aiStatus.innerHTML = type === 'loading' ? '<span class="ai-spinner"></span><span>' + message + '</span>' : message;
        aiStatus.style.display = 'flex';
    }

    function pollImageOptimization(optimizationId, originalUrl, insertIndex) {
        const maxAttempts = 10;
        let attempts = 0;
        const poll = setInterval(async () => {
            attempts++;
            try {
                const result = await AppHttp.json(`/admin/image-status/${optimizationId}`, { silent: true });
                if (result.status === 'completed') {
                    clearInterval(poll);
                    updateImageToOptimized(originalUrl, result.sizes, result.compression_ratio, insertIndex);
                    console.log(`✓ 图片已优化，大小减少${result.compression_ratio.toFixed(0)}%`);
                } else if (result.status === 'failed') {
                    clearInterval(poll);
                    console.warn('图片优化失败，继续使用原图');
                }
            } catch (error) {
                console.error('查询优化状态失败:', error);
            }
            if (attempts >= maxAttempts) {
                clearInterval(poll);
            }
        }, 2000);
    }

    function updateImageToOptimized(originalUrl, sizes, compressionRatio, insertIndex) {
        if (!window.quill) return;
        const editor = window.quill.root;
        const images = editor.querySelectorAll('img');
        let targetImage = null;
        for (let img of images) {
            if (img.src.includes(originalUrl) || img.src === originalUrl) {
                targetImage = img;
                break;
            }
        }
        if (targetImage && sizes) {
            targetImage.srcset = `${sizes.thumbnail} 150w, ${sizes.medium} 600w, ${sizes.large} 1200w`;
            targetImage.sizes = '(max-width: 600px) 150px, (max-width: 1200px) 600px, 1200px';
            targetImage.src = sizes.medium;
            showOptimizationBadge(targetImage, compressionRatio);
        }
    }

    function showOptimizationBadge(imgElement, compressionRatio) {
        const badge = document.createElement('div');
        badge.className = 'image-optimized-badge';
        badge.textContent = `✓ 已优化 ${compressionRatio.toFixed(0)}%`;
        badge.style.cssText = `position:absolute;top:5px;right:5px;background:rgba(0,200,0,0.9);color:white;padding:4px 8px;border-radius:4px;font-size:12px;z-index:10;pointer-events:none;`;
        imgElement.style.position = imgElement.style.position || 'relative';
        if (imgElement.parentNode) {
            imgElement.parentNode.style.position = 'relative';
            imgElement.parentNode.appendChild(badge);
        }
        setTimeout(() => badge.remove(), 3000);
    }
});
