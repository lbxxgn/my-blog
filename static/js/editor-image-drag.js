// 编辑器图片拖拽排版：Markdown/HTML 源码模式的块级预览拖图 + 富文本 Quill 内直接拖图。
(function (global) {
    'use strict';

    function csrfToken() {
        return document.querySelector('meta[name="csrf_token"]')?.content || '';
    }

    function toast(message, type) {
        if (typeof global.showAppToast === 'function') global.showAppToast(message, type || 'success');
    }

    function postJSON(url, body) {
        return global.AppHttp.json(url, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': csrfToken(),
                'Accept': 'application/json',
            },
            body: JSON.stringify(body),
            acceptErrors: true,
            silent: true,
        });
    }

    function mountPreviewDrag() {
        var textarea = document.getElementById('content');
        var preview = document.getElementById('markdownPreview');
        if (!textarea || !preview || preview.dataset.dragMounted === '1') return;
        preview.dataset.dragMounted = '1';

        var toolbar = document.createElement('div');
        toolbar.className = 'img-drag-toolbar';
        var hint = document.createElement('span');
        hint.className = 'img-drag-hint';
        hint.textContent = '可直接拖动下方预览里的图片到想要的位置松手（或点选图片后再点目标位置），保存文章后生效。';
        var cleanBtn = document.createElement('button');
        cleanBtn.type = 'button';
        cleanBtn.className = 'btn btn-sm btn-secondary img-drag-clean-btn';
        cleanBtn.textContent = '整理为 Markdown 段落';
        var removeHintBtn = document.createElement('button');
        removeHintBtn.type = 'button';
        removeHintBtn.className = 'btn btn-sm btn-secondary img-drag-remove-hint-btn';
        removeHintBtn.textContent = '去掉「配图建议」提示';
        removeHintBtn.hidden = true;
        var sourceToggleBtn = document.createElement('button');
        sourceToggleBtn.type = 'button';
        sourceToggleBtn.className = 'btn btn-sm btn-secondary img-drag-source-toggle';
        sourceToggleBtn.textContent = '打开预览拖图';
        sourceToggleBtn.hidden = true;
        toolbar.appendChild(hint);
        toolbar.appendChild(cleanBtn);
        toolbar.appendChild(removeHintBtn);
        toolbar.appendChild(sourceToggleBtn);
        preview.parentNode.insertBefore(toolbar, preview);

        var dropLine = document.createElement('div');
        dropLine.className = 'preview-drop-line';
        dropLine.textContent = '松开放在这里';

        var dragState = null;
        var dropTarget = null;
        var selectedImage = null;
        var moving = false;
        var lastDropTime = 0;
        var sourcePreviewOn = false;

        function currentFormat() {
            return document.getElementById('contentFormat')?.value === 'markdown' ? 'markdown' : 'html';
        }

        function syncToolbarVisibility() {
            var fmt = currentFormat();
            var isSourceHtml = fmt === 'html' && textarea.classList.contains('source-mode');
            sourceToggleBtn.hidden = !isSourceHtml;
            cleanBtn.hidden = fmt !== 'markdown';
            removeHintBtn.hidden = fmt !== 'markdown' || !/配图建议/.test(textarea.value || '');
            sourceToggleBtn.textContent = sourcePreviewOn ? '收起预览拖图' : '打开预览拖图';
            var inMarkdownDrag = fmt === 'markdown' || (isSourceHtml && sourcePreviewOn);
            toolbar.classList.toggle('is-inactive', !inMarkdownDrag);
            hint.style.display = inMarkdownDrag ? '' : 'none';
        }

        function findImageInfo(img) {
            var blockEl = img.closest ? img.closest('.preview-block') : null;
            if (!blockEl || !preview.contains(blockEl)) return null;
            var imgs = Array.from(blockEl.querySelectorAll('img'));
            var imageIndex = imgs.indexOf(img);
            if (imageIndex < 0) return null;
            return {
                block_index: Number(blockEl.getAttribute('data-block-index')),
                image_index: imageIndex,
            };
        }

        function clearSelection() {
            selectedImage = null;
            Array.prototype.forEach.call(preview.querySelectorAll('.img-drag-selected'), function (n) {
                n.classList.remove('img-drag-selected');
            });
            hint.classList.remove('is-attention');
            syncHintDefault();
        }

        function syncHintDefault() {
            hint.textContent = '可直接拖动下方预览里的图片到想要的位置松手（或点选图片后再点目标位置），保存文章后生效。';
        }

        function showDropLine(blockEl, position) {
            dropTarget = {
                target_index: Number(blockEl.getAttribute('data-block-index')),
                position: position,
            };
            if (position === 'before') preview.insertBefore(dropLine, blockEl);
            else preview.insertBefore(dropLine, blockEl.nextSibling);
            dropLine.classList.add('is-visible');
        }

        function hideDropLine() {
            if (dropLine.parentNode) dropLine.parentNode.removeChild(dropLine);
            dropTarget = null;
        }

        async function doMove(info, target) {
            if (!info || !target || moving) return;
            if (info.block_index === target.target_index) {
                clearSelection();
                return;
            }
            moving = true;
            hint.textContent = '正在移动图片…';
            try {
                var data = await postJSON('/admin/move-image', {
                    content: textarea.value || '',
                    content_format: currentFormat(),
                    block_index: info.block_index,
                    image_index: info.image_index,
                    target_index: target.target_index,
                    position: target.position,
                });
                if (!data || !data.success) {
                    throw new Error((data && (data.error || data.message)) || '移动图片失败');
                }
                clearSelection();
                textarea.value = data.content;
                if (typeof global.renderEditorPreviewBlocks === 'function' && data.blocks) {
                    global.renderEditorPreviewBlocks(data.blocks);
                }
                textarea.dispatchEvent(new Event('input', { bubbles: true }));
                window.dispatchEvent(new CustomEvent('editor:images-updated'));
                hint.textContent = '已移动图片位置（记得点「保存」让修改生效）。';
            } catch (err) {
                hint.textContent = '移动失败：' + (err && err.message ? err.message : '网络异常');
                toast(hint.textContent, 'error');
            } finally {
                moving = false;
            }
        }

        preview.addEventListener('dragstart', function (e) {
            var img = e.target && e.target.tagName === 'IMG' ? e.target : null;
            if (!img) return;
            var info = findImageInfo(img);
            if (!info) {
                e.preventDefault();
                return;
            }
            clearSelection();
            dragState = info;
            img.classList.add('is-dragging-src');
            if (e.dataTransfer) {
                e.dataTransfer.effectAllowed = 'move';
                try { e.dataTransfer.setData('text/plain', 'move-image'); } catch (err) {}
            }
            e.stopPropagation();
        });

        preview.addEventListener('dragend', function () {
            dragState = null;
            hideDropLine();
            Array.prototype.forEach.call(preview.querySelectorAll('.is-dragging-src'), function (n) {
                n.classList.remove('is-dragging-src');
            });
        });

        preview.addEventListener('dragover', function (e) {
            if (!dragState) return;
            e.preventDefault();
            e.stopPropagation();
            if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
            var blockEl = e.target && e.target.closest ? e.target.closest('.preview-block') : null;
            var blocks = preview.querySelectorAll('.preview-block');
            if (!blockEl && blocks.length) {
                blockEl = (e.clientY < blocks[0].getBoundingClientRect().top) ? blocks[0] : blocks[blocks.length - 1];
            }
            if (!blockEl) return;
            var rect = blockEl.getBoundingClientRect();
            var position = (rect.height > 0 && e.clientY < rect.top + rect.height / 2) ? 'before' : 'after';
            showDropLine(blockEl, position);
        });

        preview.addEventListener('drop', function (e) {
            if (!dragState) return;
            e.preventDefault();
            e.stopPropagation();
            lastDropTime = Date.now();
            var info = dragState;
            var target = dropTarget;
            dragState = null;
            hideDropLine();
            Array.prototype.forEach.call(preview.querySelectorAll('.is-dragging-src'), function (n) {
                n.classList.remove('is-dragging-src');
            });
            if (target) doMove(info, target);
        });

        preview.addEventListener('click', function (e) {
            if (Date.now() - lastDropTime < 200 || moving || dragState) return;
            var img = e.target && e.target.tagName === 'IMG' ? e.target : null;
            if (selectedImage) {
                var blockEl = e.target && e.target.closest ? e.target.closest('.preview-block') : null;
                if (img && findImageInfo(img) && findImageInfo(img).block_index === selectedImage.block_index
                        && findImageInfo(img).image_index === selectedImage.image_index) {
                    clearSelection();
                    return;
                }
                if (blockEl) {
                    var rect = blockEl.getBoundingClientRect();
                    var position = (rect.height > 0 && e.clientY < rect.top + rect.height / 2) ? 'before' : 'after';
                    var info = selectedImage;
                    clearSelection();
                    doMove(info, {
                        target_index: Number(blockEl.getAttribute('data-block-index')),
                        position: position,
                    });
                    return;
                }
            }
            if (img) {
                var info2 = findImageInfo(img);
                if (!info2) return;
                clearSelection();
                selectedImage = info2;
                img.classList.add('img-drag-selected');
                hint.textContent = '已选中这张图片：现在点击预览里想插入的位置（点的上半部插到该块前、下半部插到该块后），或按 Esc 取消。';
                hint.classList.add('is-attention');
            }
        });

        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape' && selectedImage) clearSelection();
        });

        cleanBtn.addEventListener('click', async function () {
            if (moving) return;
            cleanBtn.disabled = true;
            hint.textContent = '正在把 HTML 标签整理为标准 Markdown 段落…';
            try {
                var data = await postJSON('/admin/convert-format', { content: textarea.value || '', to: 'markdown' });
                if (!data || !data.success) throw new Error((data && data.error) || '整理失败');
                var md = String(data.content || '').replace(/\s+(?=> 配图建议)/g, '\n\n').trim();
                textarea.value = md;
                textarea.dispatchEvent(new Event('input', { bubbles: true }));
                hint.textContent = '已整理为标准 Markdown（每张图是独立的 ![](...) 行），可直接拖动图片到对应位置。';
            } catch (err) {
                hint.textContent = '整理失败：' + (err && err.message ? err.message : '网络异常');
            } finally {
                cleanBtn.disabled = false;
                syncToolbarVisibility();
            }
        });

        removeHintBtn.addEventListener('click', function () {
            var lines = (textarea.value || '').split('\n').filter(function (line) {
                return !/^\s*>\s*配图建议[:：]/.test(line);
            });
            textarea.value = lines.join('\n').replace(/\n{3,}/g, '\n\n').trim();
            textarea.dispatchEvent(new Event('input', { bubbles: true }));
            syncToolbarVisibility();
            toast('已去掉「配图建议」提示行，保存文章后生效');
        });

        sourceToggleBtn.addEventListener('click', function () {
            sourcePreviewOn = !sourcePreviewOn;
            if (typeof global.toggleEditorSourcePreview === 'function') {
                global.toggleEditorSourcePreview(sourcePreviewOn);
            }
            syncToolbarVisibility();
        });

        textarea.addEventListener('input', syncToolbarVisibility);
        window.addEventListener('editor:preview-blocks-rendered', syncToolbarVisibility);

        function decorateImages() {
            Array.prototype.forEach.call(preview.querySelectorAll('img'), function (img) {
                if (img.getAttribute('data-img-drag-bound') === '1') return;
                img.setAttribute('data-img-drag-bound', '1');
                img.draggable = true;
                img.classList.add('img-drag-item');
            });
        }

        if (typeof MutationObserver !== 'undefined') {
            var observer = new MutationObserver(decorateImages);
            observer.observe(preview, { childList: true, subtree: true });
        }
        syncToolbarVisibility();
        decorateImages();
    }

    function mountQuillDrag() {
        var quill = global.quill;
        if (!quill || !quill.root || quill.root.dataset.imgDragBound === '1') return;
        quill.root.dataset.imgDragBound = '1';

        var container = quill.root.parentNode;
        if (container) container.style.position = 'relative';
        var dropLine = document.createElement('div');
        dropLine.className = 'quill-img-drop-line';
        var qDrag = null;
        var qTarget = null;

        function decorateQuillImages() {
            Array.prototype.forEach.call(quill.root.querySelectorAll('img'), function (img) {
                if (img.getAttribute('draggable') !== 'true') img.setAttribute('draggable', 'true');
                img.classList.add('quill-draggable-img');
            });
        }

        function hideLine() {
            if (dropLine.parentNode) dropLine.parentNode.removeChild(dropLine);
            qTarget = null;
        }

        function isVisual() {
            return typeof global.isVisualRichTextMode !== 'function' || global.isVisualRichTextMode();
        }

        quill.root.addEventListener('dragstart', function (e) {
            if (!isVisual()) return;
            var img = e.target && e.target.tagName === 'IMG' ? e.target : null;
            if (!img) return;
            qDrag = { img: img };
            img.classList.add('quill-img-dragging');
            if (e.dataTransfer) {
                e.dataTransfer.effectAllowed = 'move';
                try { e.dataTransfer.setData('text/x-quill-img', img.getAttribute('src') || 'img'); } catch (err) {}
            }
            e.stopPropagation();
        });

        quill.root.addEventListener('dragover', function (e) {
            if (!qDrag || !isVisual()) return;
            e.preventDefault();
            e.stopPropagation();
            if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
            var el = e.target && e.target.closest
                ? e.target.closest('p, h1, h2, h3, h4, h5, h6, li, blockquote, pre, figure')
                : null;
            if (!el || !quill.root.contains(el)) return;
            var rect = el.getBoundingClientRect();
            var position = (rect.height > 0 && e.clientY < rect.top + rect.height / 2) ? 'before' : 'after';
            var containerRect = container.getBoundingClientRect();
            var top = rect.top - containerRect.top + (position === 'after' ? rect.height : 0) + container.scrollTop;
            dropLine.style.top = top + 'px';
            if (!dropLine.parentNode) container.appendChild(dropLine);
            dropLine.classList.add('is-visible');
            qTarget = { blockEl: el, position: position };
        });

        quill.root.addEventListener('drop', function (e) {
            if (!qDrag || !isVisual()) return;
            e.preventDefault();
            e.stopPropagation();
            var img = qDrag.img;
            var target = qTarget;
            qDrag = null;
            hideLine();
            img.classList.remove('quill-img-dragging');
            if (!target || !quill.root.contains(img) || !quill.root.contains(target.blockEl)) return;

            try {
                var QuillRef = global.Quill;
                var imgBlot = QuillRef.find(img);
                if (!imgBlot) return;
                var imgIndex = quill.getIndex(imgBlot);
                var lineInfo = quill.getLine(imgIndex);
                var lineBlot = lineInfo && lineInfo[0];
                var lineIndex = lineBlot ? quill.getIndex(lineBlot) : imgIndex;
                var lineLen = lineBlot ? lineBlot.length() : 2;
                var lineText = lineBlot ? quill.getText(lineIndex, lineLen) : '';
                var lineOnlyImg = lineText.replace(/\n/g, '').trim() === '';

                var removePos = lineOnlyImg && quill.getLength() > lineLen ? lineIndex : imgIndex;
                var removeLen = removePos === lineIndex && lineOnlyImg && quill.getLength() > lineLen ? lineLen : 1;

                var tBlot = QuillRef.find(target.blockEl);
                var insertPos = tBlot ? quill.getIndex(tBlot) : 0;
                if (target.position === 'after' && tBlot) insertPos += tBlot.length();

                if (insertPos > removePos + removeLen) insertPos -= removeLen;
                else if (insertPos > removePos) insertPos = removePos;
                insertPos = Math.max(0, Math.min(insertPos, quill.getLength() - 1));

                var full = quill.getContents();
                var moved = full.slice(removePos, removePos + removeLen);
                var rest = full.slice(0, removePos).concat(full.slice(removePos + removeLen));
                var next = rest.slice(0, insertPos).concat(moved).concat(rest.slice(insertPos));
                quill.setContents(next, 'user');
                quill.setSelection(Math.min(insertPos, Math.max(0, quill.getLength() - 1)), 0, 'silent');

                var textarea = document.getElementById('content');
                if (textarea) textarea.value = quill.root.innerHTML;
                window.dispatchEvent(new CustomEvent('editor:content-change', {
                    detail: { html: quill.root.innerHTML, text: quill.getText().trim() }
                }));
                window.dispatchEvent(new CustomEvent('editor:images-updated'));
                toast('已调整图片位置，保存文章后生效');
            } catch (err) {
                toast('移动图片失败：' + (err && err.message ? err.message : '未知错误'), 'error');
            }
        });

        quill.root.addEventListener('dragend', function () {
            qDrag = null;
            hideLine();
            Array.prototype.forEach.call(quill.root.querySelectorAll('.quill-img-dragging'), function (n) {
                n.classList.remove('quill-img-dragging');
            });
        });

        if (typeof MutationObserver !== 'undefined') {
            var obs = new MutationObserver(decorateQuillImages);
            obs.observe(quill.root, { childList: true, subtree: true });
        }
        decorateQuillImages();
    }

    function mountAutoArrange() {
        var btn = document.getElementById('autoArrangeImagesBtn');
        var bar = document.getElementById('editorSmartLayoutBar');
        var statusEl = document.getElementById('autoArrangeHint');
        var textarea = document.getElementById('content');
        if (!btn || !bar || !textarea || bar.dataset.mounted === '1') return;
        bar.dataset.mounted = '1';
        var busy = false;

        function currentContentAndFormat() {
            if (typeof global.getEditorContent === 'function') {
                var snap = global.getEditorContent();
                if (snap && typeof snap.raw === 'string') {
                    return { content: snap.raw, format: snap.content_format === 'markdown' ? 'markdown' : 'html', visual: !!snap.is_visual };
                }
            }
            return { content: textarea.value || '', format: document.getElementById('contentFormat')?.value === 'markdown' ? 'markdown' : 'html', visual: false };
        }

        function syncVisibility() {
            var cur = currentContentAndFormat();
            bar.hidden = !/配图建议/.test(cur.content || '');
        }

        btn.addEventListener('click', async function () {
            if (busy) return;
            busy = true;
            btn.disabled = true;
            btn.textContent = '正在自动摆图…';
            var oldHint = statusEl ? statusEl.textContent : '';
            if (statusEl) statusEl.textContent = '正在按提示顺序摆放图片并清理提示文字…';
            try {
                var cur = currentContentAndFormat();
                var data = await postJSON('/admin/auto-arrange-images', {
                    content: cur.content, content_format: cur.format,
                });
                if (!data || !data.success) throw new Error((data && data.error) || '自动摆图失败');
                if (!data.placed_count) {
                    toast('正文里没有可配对的配图建议，直接拖动图片摆放即可');
                    if (statusEl) statusEl.textContent = oldHint || '可直接拖动图片调整位置。';
                    return;
                }
                var quill = global.quill;
                if (cur.format === 'html' && quill && typeof global.isVisualRichTextMode === 'function' && global.isVisualRichTextMode()) {
                    var delta = quill.clipboard.convert({ html: data.content, text: '' });
                    quill.setContents(delta, 'user');
                    textarea.value = quill.root.innerHTML;
                } else {
                    textarea.value = data.content;
                }
                textarea.dispatchEvent(new Event('input', { bubbles: true }));
                window.dispatchEvent(new CustomEvent('editor:content-change', {
                    detail: { html: textarea.value, text: quill ? quill.getText().trim() : textarea.value }
                }));
                window.dispatchEvent(new CustomEvent('editor:images-updated'));
                toast('已自动摆好 ' + data.placed_count + ' 张图片并清掉提示，确认后点「保存」生效');
                bar.hidden = true;
            } catch (err) {
                toast('自动摆图失败：' + (err && err.message ? err.message : '网络异常'), 'error');
                if (statusEl) statusEl.textContent = '自动摆图失败，可手动拖动图片。';
            } finally {
                busy = false;
                btn.disabled = false;
                btn.textContent = '按配图建议一键摆图';
            }
        });

        window.addEventListener('editor:content-change', syncVisibility);
        textarea.addEventListener('input', syncVisibility);
        syncVisibility();
    }

    function init() {
        mountAutoArrange();
        mountPreviewDrag();
        mountQuillDrag();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }

    global.EditorImageDrag = { init: init, mountPreviewDrag: mountPreviewDrag, mountQuillDrag: mountQuillDrag, mountAutoArrange: mountAutoArrange };
})(window);
