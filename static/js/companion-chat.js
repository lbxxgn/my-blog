(function (global) {
    'use strict';

    function mount(root) {
        if (!root || root.companionChat || !global.Companion) return root.companionChat || null;

        var urls = root.dataset;
        var kind = urls.kind === 'post' ? 'post' : 'general';
        var postId = Number(urls.postId) || null;
        var compact = urls.compact === '1';
        var displayName = (urls.companionName || '').trim() || '伴侣';
        var messagesEl = root.querySelector('[data-chat-messages]');
        var form = root.querySelector('[data-chat-form]');
        var input = root.querySelector('[data-chat-input]');
        var modeSelect = root.querySelector('[data-chat-mode]');
        var sendButton = root.querySelector('[data-chat-send]');
        var startButton = root.querySelector('[data-chat-start]');
        var statusEl = root.querySelector('[data-chat-status]');
        var makeDecisionButton = root.querySelector('[data-make-decision]');
        var blindButton = root.querySelector('[data-chat-blind]');
        var blindArmed = false;
        var backgroundTimers = [];
        var imageInput = root.querySelector('[data-chat-image-input]');
        var imageBtn = root.querySelector('[data-chat-image-btn]');
        var imagePreview = root.querySelector('[data-chat-image-preview]');
        var pendingImages = [];
        var uploadingImageCount = 0;
        var threadSelect = root.querySelector('[data-chat-thread-select]');
        var newThreadBtn = root.querySelector('[data-chat-thread-new]');
        var renameThreadBtn = root.querySelector('[data-chat-thread-rename]');
        var archiveThreadBtn = root.querySelector('[data-chat-thread-archive]');
        var railToggleBtn = root.querySelector('[data-chat-rail-toggle]');
        var threadMore = root.querySelector('[data-chat-thread-more]');
        var threadMoreBtn = root.querySelector('[data-chat-thread-more-btn]');
        var threadsList = [];
        var conversationId = null;
        var state = { messages: [], busy: false, loading: false };

        function generalListUrl() {
            var base = urls.generalUrl + '?limit=' + (compact ? 20 : 50);
            if (kind !== 'post' && conversationId) {
                base += '&conversation_id=' + encodeURIComponent(conversationId);
            }
            return base;
        }

        function renderThreadOptions(list, activeId) {
            threadsList = (list || []).slice();
            if (!threadSelect) return;
            threadSelect.textContent = '';
            threadsList.forEach(function (t) {
                var opt = document.createElement('option');
                opt.value = String(t.id);
                var title = t.title || '未命名话题';
                opt.textContent = title + (t.message_count ? '（' + t.message_count + '）' : '');
                threadSelect.appendChild(opt);
            });
            if (activeId) threadSelect.value = String(activeId);
        }

        async function refreshThreads() {
            if (kind !== 'general') return;
            try {
                var data = await global.Companion.request('/api/companion/conversations');
                renderThreadOptions(data.conversations || [], conversationId);
            } catch (error) {
                // 下拉刷新失败不打断对话
            }
        }

        function emptyCopy() {
            if (compact) return {
                emptyTitle: '我在，想说点什么？',
                emptyText: '一句没头没尾的话也可以。'
            };
            if (kind === 'post') return {
                emptyTitle: '还没有聊过这条记录',
                emptyText: '可以让' + displayName + '先读读这条，也可以直接写下你的想法。'
            };
            return {
                emptyTitle: '这段对话从这里开始',
                emptyText: '不用想清楚再开口。说什么都可以。'
            };
        }

        function render(messages) {
            state.messages = (messages || []).slice();
            var copy = emptyCopy();
            var renderOptions = Object.assign({
                compact: compact,
                proactiveFeedbackUrl: urls.proactiveFeedbackUrl || '/api/companion/proactive/feedback'
            }, copy);
            global.Companion.renderMessages(state.messages, messagesEl, renderOptions);
            if (startButton) startButton.hidden = state.messages.length > 0;
            syncMode();
        }

        function setStatus(text, withSettingsLink) {
            if (!statusEl) return;
            statusEl.textContent = text || '';
            if (withSettingsLink && urls.settingsPageUrl) {
                var link = document.createElement('a');
                link.href = urls.settingsPageUrl;
                link.textContent = '去开启';
                link.className = 'companion-inline-link';
                statusEl.appendChild(document.createTextNode(' '));
                statusEl.appendChild(link);
            }
        }

        function renderLoadError(message) {
            if (!messagesEl) return;
            messagesEl.textContent = '';
            var box = global.Companion.element('div', 'companion-chat-load-error');
            box.appendChild(global.Companion.element('p', '', message));
            if (urls.settingsPageUrl) {
                var link = global.Companion.element('a', 'btn btn-sm', '去' + displayName + '设置看看');
                link.href = urls.settingsPageUrl;
                box.appendChild(link);
            }
            messagesEl.appendChild(box);
        }

        function syncMode() {
            var decisionMode = modeSelect && modeSelect.value === 'decision';
            root.classList.toggle('is-decision-mode', Boolean(decisionMode));
            if (makeDecisionButton) makeDecisionButton.hidden = !decisionMode;
        }

        function syncBlindButton() {
            if (!blindButton) return;
            blindButton.setAttribute('aria-pressed', blindArmed ? 'true' : 'false');
            blindButton.classList.toggle('is-active', blindArmed);
        }

        function messagesSignature(list) {
            if (!list || !list.length) return '0:0';
            return list.length + ':' + list[list.length - 1].id;
        }

        function scheduleBackgroundRefresh() {
            if (kind !== 'general') return;
            backgroundTimers.forEach(function (timer) { global.clearTimeout(timer); });
            backgroundTimers = [];
            [4500, 12000].forEach(function (delay) {
                backgroundTimers.push(global.setTimeout(async function () {
                    if (state.busy || state.loading || (global.document && global.document.hidden)) return;
                    if (root.dataset.loaded !== '1') return;
                    try {
                        var url = generalListUrl();
                        var data = await global.Companion.request(url);
                        var fresh = data.messages || [];
                        if (data.conversation_id && data.conversation_id === conversationId
                                && messagesSignature(fresh) !== messagesSignature(state.messages)) {
                            render(fresh);
                        }
                    } catch (error) {
                        // 静默失败不影响正在进行的对话
                    }
                }, delay));
            });
        }

        function setBusy(busy, text) {
            state.busy = busy;
            if (sendButton) sendButton.disabled = busy;
            if (startButton) startButton.disabled = busy;
            root.classList.toggle('is-busy', busy);
            setStatus(text || '', false);
        }

        async function load(force) {
            if (state.loading || (root.dataset.loaded === '1' && !force)) return;
            state.loading = true;
            try {
                var url = kind === 'post'
                    ? urls.conversationUrl + '?post_id=' + encodeURIComponent(postId) + '&limit=50'
                    : generalListUrl();
                var data = await global.Companion.request(url);
                if (kind !== 'post' && data.conversation_id) conversationId = data.conversation_id;
                render(data.messages || []);
                if (kind === 'general') {
                    if (data.threads) renderThreadOptions(data.threads, conversationId);
                    else refreshThreads();
                }
                root.dataset.loaded = '1';
                if (!root.dataset.bgScheduled) {
                    root.dataset.bgScheduled = '1';
                    scheduleBackgroundRefresh();
                }
            } catch (error) {
                renderLoadError(error.message);
            } finally {
                state.loading = false;
            }
        }

        function renderPendingImages() {
            if (!imagePreview) return;
            imagePreview.textContent = '';
            imagePreview.hidden = pendingImages.length === 0;
            pendingImages.forEach(function (item, idx) {
                var cell = document.createElement('span');
                cell.className = 'companion-pending-image-item';
                var img = document.createElement('img');
                img.src = item.url;
                img.alt = '待发送图片';
                img.className = 'companion-pending-image-thumb';
                var rm = document.createElement('button');
                rm.type = 'button';
                rm.className = 'companion-pending-image-remove';
                rm.textContent = '×';
                rm.setAttribute('aria-label', '移除这张图片');
                rm.addEventListener('click', function () {
                    pendingImages.splice(idx, 1);
                    renderPendingImages();
                });
                cell.appendChild(img);
                cell.appendChild(rm);
                imagePreview.appendChild(cell);
            });
        }

        async function uploadChatImages(files) {
            var list = Array.prototype.slice.call(files || []);
            if (!list.length) return;
            var room = Math.max(0, 4 - pendingImages.length);
            list = list.slice(0, room);
            if (!list.length) {
                setStatus('一次最多先发 4 张图片', false);
                return;
            }
            for (var i = 0; i < list.length; i += 1) {
                (function (file) {
                    uploadingImageCount += 1;
                    setStatus('正在上传图片…', false);
                    var fd = new global.FormData();
                    fd.append('image', file);
                    global.fetch('/api/companion/upload-image', {
                        method: 'POST',
                        headers: { 'X-CSRFToken': global.AppHttp.getCsrfToken() },
                        body: fd
                    }).then(function (r) { return r.json().catch(function () { return {}; }); })
                        .then(function (data) {
                            if (data && data.success && data.url) {
                                pendingImages.push({ url: data.url });
                                renderPendingImages();
                            } else {
                                global.Companion.toast((data && data.error) || '图片上传失败', 'error');
                            }
                        }).catch(function (e) {
                            global.Companion.toast('图片上传失败：' + (e && e.message || '网络异常'), 'error');
                        }).finally(function () {
                            uploadingImageCount -= 1;
                            if (!state.busy && uploadingImageCount === 0) setStatus('', false);
                        });
                })(list[i]);
            }
            if (imageInput) imageInput.value = '';
        }

        if (imageBtn && imageInput) {
            imageBtn.addEventListener('click', function () {
                if (!state.busy) imageInput.click();
            });
            imageInput.addEventListener('change', function () {
                uploadChatImages(imageInput.files);
            });
        }

        async function send(message, allowEmpty) {
            if (state.busy) return;
            message = String(message || '').trim();
            var imagesToSend = pendingImages.map(function (it) { return it.url; });
            if (!message && !imagesToSend.length && !(kind === 'post' && allowEmpty)) {
                if (input) input.focus();
                return;
            }
            if (uploadingImageCount > 0) {
                setStatus('图片还在上传中，等它传完再发～', false);
                return;
            }
            var mode = modeSelect ? modeSelect.value : (urls.defaultMode || 'understand');
            var useBlind = blindArmed;
            if (useBlind) {
                blindArmed = false;
                syncBlindButton();
            }
            pendingImages = [];
            renderPendingImages();
            render(state.messages);
            global.Companion.appendMessageNode(
                messagesEl, 'user', message || (imagesToSend.length ? '（发来了 ' + imagesToSend.length + ' 张图片）' : '请先读读这条记录'), 'is-pending');
            global.Companion.appendMessageNode(
                messagesEl, 'assistant', useBlind ? '我在用两个视角分别想……' : '我在想想……', 'is-typing');
            setBusy(true, useBlind
                ? '双视角对照中：一个熟悉你，一个不带过去印象，会比平常多几秒…'
                : (kind === 'post' && allowEmpty
                    ? displayName + '正在读这条记录…'
                    : displayName + '正在听，也在想你说过的话…'));
            if (input) {
                input.value = '';
                resizeInput();
            }

            setRailOpen(false);
            var payload = { message: message, mode: mode, compact: compact };
            if (useBlind) payload.blind = true;
            if (kind === 'post') payload.post_id = postId;
            if (kind !== 'post' && conversationId) payload.conversation_id = conversationId;
            if (imagesToSend.length) payload.images = imagesToSend;
            try {
                var url = kind === 'post' ? urls.conversationUrl : urls.generalUrl;
                var data = await sendSmart(url, payload);
                if (kind !== 'post' && data.conversation_id) {
                    var cidChanged = conversationId !== data.conversation_id;
                    conversationId = data.conversation_id;
                    if (threadSelect) threadSelect.value = String(conversationId);
                    if (cidChanged || data.messages) refreshThreads();
                }
                render(data.messages || []);
                root.dataset.loaded = '1';
                setBusy(false, '');
                if (data.assertion_saved) {
                    global.Companion.toast('已把你的这句纠正记入长期理解，可在后台撤销');
                } else if (data.explicit_memory && data.explicit_memory.type === 'remember') {
                    global.Companion.toast('已记进长期记忆，换个地方聊也会记得');
                } else if (data.explicit_memory && data.explicit_memory.type === 'forget') {
                    global.Companion.toast('已按你说的忘掉，以后不再自动记起');
                } else if (data.tool_actions && data.tool_actions.length) {
                    notifyToolActions(data.tool_actions);
                } else if (data.memory_actions && data.memory_actions.length) {
                    global.Companion.toast(displayName + '自己更新了你的长期记忆');
                }
            } catch (error) {
                if (input && message && !input.value) {
                    input.value = message;
                    resizeInput();
                }
                if (imagesToSend.length && !pendingImages.length) {
                    pendingImages = imagesToSend.map(function (u) { return { url: u }; });
                    renderPendingImages();
                }
                render(state.messages);
                setBusy(false, error.message);
                setStatus(error.message, error.message.indexOf('开启') !== -1);
            }
        }

        function notifyToolActions(actions) {
            var hasDraft = false;
            var hasReminder = false;
            var hasJournal = false;
            var hasOther = false;
            (actions || []).forEach(function (act) {
                if (act.action === 'draft') hasDraft = true;
                else if (act.action === 'reminder') hasReminder = true;
                else if (act.action === 'journal') hasJournal = true;
                else if (act.action === 'save' || act.action === 'update' || act.action === 'forget') hasOther = true;
            });
            if (hasDraft) global.Companion.toast('已整理成未发布草稿，可点回复里的链接去编辑');
            if (hasReminder) global.Companion.toast('已按约定设好定时提醒');
            if (hasJournal) global.Companion.toast('已记进日常事件流');
            if (hasOther) global.Companion.toast(displayName + '自己更新了你的长期记忆');
        }

        async function sendSmart(url, payload) {
            var streamUrl = urls.streamUrl || '/api/companion/chat/stream';
            try {
                return await sendViaSse(streamUrl, payload);
            } catch (streamError) {
                if (streamError && streamError.noFallback) throw streamError;
                return global.Companion.request(url, global.Companion.jsonOptions('POST', payload, 0));
            }
        }

        async function sendViaSse(streamUrl, payload) {
            var response = await global.fetch(streamUrl, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Accept': 'text/event-stream',
                    'X-CSRFToken': global.AppHttp.getCsrfToken()
                },
                body: JSON.stringify(payload)
            });
            var contentType = response.headers.get('content-type') || '';
            if (!response.ok || contentType.indexOf('text/event-stream') === -1 || !response.body) {
                throw new Error('stream unavailable');
            }
            var reader = response.body.getReader();
            var decoder = new TextDecoder('utf-8');
            var buffer = '';
            var acc = '';
            var bubble = null;
            var typingNode = messagesEl ? messagesEl.querySelector('.companion-message.is-typing') : null;
            var result = null;
            var streamError = null;

            function applyDelta(piece) {
                if (!piece) return;
                acc += piece;
                if (!bubble && messagesEl) {
                    if (typingNode && typingNode.parentNode) typingNode.parentNode.removeChild(typingNode);
                    bubble = global.Companion.appendMessageNode(messagesEl, 'assistant', acc, 'is-streaming');
                    setStatus('', false);
                }
                if (bubble) {
                    var contentNode = bubble.querySelector('.companion-message-content');
                    if (contentNode) contentNode.textContent = acc;
                    messagesEl.scrollTop = messagesEl.scrollHeight;
                }
            }

            function handleBlock(block) {
                var lines = block.split('\n');
                lines.forEach(function (line) {
                    if (line.indexOf('data:') !== 0) return;
                    var raw = line.slice(5).replace(/^ /, '');
                    var ev;
                    try { ev = JSON.parse(raw); } catch (e) { return; }
                    if (ev.type === 'status') setStatus(ev.text || '', false);
                    else if (ev.type === 'tool_step') setStatus('✓ ' + (ev.text || '已处理'), false);
                    else if (ev.type === 'delta') applyDelta(ev.text || '');
                    else if (ev.type === 'done') result = ev.result;
                    else if (ev.type === 'error') streamError = new Error(ev.error || '回应失败');
                });
            }

            try {
                while (true) {
                    var step = await reader.read();
                    if (step.value) {
                        buffer += decoder.decode(step.value, { stream: !step.done });
                        var parts = buffer.split('\n\n');
                        buffer = parts.pop();
                        parts.forEach(function (b) { if (b.trim()) handleBlock(b); });
                    }
                    if (step.done) {
                        if (buffer.trim()) handleBlock(buffer);
                        break;
                    }
                }
            } catch (readError) {
                readError.noFallback = true;
                throw readError;
            }
            if (streamError) {
                streamError.noFallback = true;
                throw streamError;
            }
            if (!result || typeof result !== 'object') {
                var interrupted = new Error('流式连接中断');
                interrupted.noFallback = true;
                throw interrupted;
            }
            return result;
        }

        function resizeInput() {
            if (!input) return;
            input.style.height = 'auto';
            input.style.height = Math.min(input.scrollHeight, compact ? 110 : 220) + 'px';
        }

        if (modeSelect) modeSelect.addEventListener('change', syncMode);
        if (blindButton) {
            blindButton.addEventListener('click', function () {
                blindArmed = !blindArmed;
                syncBlindButton();
                if (blindArmed) {
                    setStatus('下一次发送会用双视角对照（只看当前处境与原始片段 vs 结合你的历史理解）', false);
                } else {
                    setStatus('', false);
                }
                if (blindArmed && input) input.focus();
            });
        }
        if (input) {
            input.addEventListener('input', resizeInput);
            input.addEventListener('keydown', function (event) {
                if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
                    event.preventDefault();
                    send(input.value, false);
                }
            });
        }
        if (form) {
            form.addEventListener('submit', function (event) {
                event.preventDefault();
                send(input ? input.value : '', false);
            });
        }
        if (startButton) {
            startButton.addEventListener('click', function () { send('', true); });
        }

        root.querySelectorAll('[data-chat-prompt]').forEach(function (button) {
            button.addEventListener('click', function () {
                if (!input) return;
                input.value = button.dataset.chatPrompt || '';
                if (modeSelect && button.dataset.mode) {
                    var exists = Array.from(modeSelect.options).some(function (option) {
                        return option.value === button.dataset.mode;
                    });
                    if (exists) modeSelect.value = button.dataset.mode;
                }
                syncMode();
                resizeInput();
                input.focus();
            });
        });

        if (makeDecisionButton) {
            makeDecisionButton.addEventListener('click', function () {
                var userMessages = state.messages
                    .filter(function (item) { return item.role === 'user'; })
                    .slice(-6)
                    .map(function (item) { return item.content; });
                var draft = input ? input.value.trim() : '';
                if (draft && userMessages.indexOf(draft) === -1) userMessages.push(draft);
                var detail = {
                    title: userMessages.length ? userMessages[userMessages.length - 1].slice(0, 28) : '',
                    situation: userMessages.join('\n'),
                    postId: postId
                };
                root.dispatchEvent(new global.CustomEvent('companion:make-decision', {
                    bubbles: true,
                    detail: detail
                }));
            });
        }

        if (threadSelect) {
            threadSelect.addEventListener('change', function () {
                if (state.busy) return;
                var nextId = Number(threadSelect.value) || null;
                if (!nextId || nextId === conversationId) return;
                conversationId = nextId;
                root.dataset.loaded = '0';
                render([]);
                load(true);
            });
        }
        if (newThreadBtn) {
            newThreadBtn.addEventListener('click', async function () {
                if (state.busy || newThreadBtn.disabled) return;
                newThreadBtn.disabled = true;
                try {
                    var data = await global.Companion.request(
                        '/api/companion/conversations',
                        global.Companion.jsonOptions('POST', { title: '新对话' })
                    );
                    conversationId = data.conversation.id;
                    renderThreadOptions(data.conversations || [], conversationId);
                    render([]);
                    root.dataset.loaded = '1';
                    setStatus('新话题已开好，聊的内容不会和别的话题混在一起', false);
                    if (input) input.focus();
                } catch (error) {
                    toastThreadError(error);
                } finally {
                    newThreadBtn.disabled = false;
                }
            });
        }
        function toastThreadError(error) {
            if (global.Companion && global.Companion.toast) global.Companion.toast(error.message, 'error');
        }
        function currentThreadTitle() {
            var found = threadsList.find(function (t) { return t.id === conversationId; });
            return found ? (found.title || '') : '';
        }
        var railEl = global.document.getElementById('companion-living-rail');
        function setRailOpen(open) {
            var layout = root.closest ? root.closest('.companion-chat-layout') : null;
            if (layout) layout.classList.toggle('is-rail-open', !!open);
            if (railToggleBtn) {
                railToggleBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
                railToggleBtn.classList.toggle('is-active', !!open);
            }
            if (open) closeThreadMore();
        }

        if (railToggleBtn) {
            railToggleBtn.addEventListener('click', function (event) {
                event.stopPropagation();
                var layout = root.closest ? root.closest('.companion-chat-layout') : null;
                var isOpen = layout ? layout.classList.contains('is-rail-open') : false;
                setRailOpen(!isOpen);
            });
        }
        function closeThreadMore() {
            if (threadMore) threadMore.classList.remove('is-open');
            if (threadMoreBtn) threadMoreBtn.setAttribute('aria-expanded', 'false');
        }
        if (threadMoreBtn && threadMore) {
            threadMoreBtn.addEventListener('click', function (event) {
                event.stopPropagation();
                var willOpen = !threadMore.classList.contains('is-open');
                if (willOpen) setRailOpen(false);
                threadMore.classList.toggle('is-open', willOpen);
                threadMoreBtn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
            });
        }
        document.addEventListener('click', function (event) {
            if (threadMore && threadMore.classList.contains('is-open') && !threadMore.contains(event.target)) {
                closeThreadMore();
            }
            var layout = root.closest ? root.closest('.companion-chat-layout') : null;
            if (layout && layout.classList.contains('is-rail-open') && global.innerWidth <= 768
                    && railEl && !railEl.contains(event.target)) {
                setRailOpen(false);
            }
        });
        document.addEventListener('keydown', function (event) {
            if (event.key !== 'Escape') return;
            closeThreadMore();
            setRailOpen(false);
        });
        if (global.innerWidth <= 768) {
            var livingDetails = global.document.querySelectorAll('[data-living-notes-card][open]');
            livingDetails.forEach(function (d) { d.open = false; });
        }

        if (renameThreadBtn) {
            renameThreadBtn.addEventListener('click', async function () {
                closeThreadMore();
                if (!conversationId || renameThreadBtn.disabled) return;
                var nextTitle = global.prompt('给这段对话起个名字：', currentThreadTitle());
                if (!nextTitle || !nextTitle.trim()) return;
                renameThreadBtn.disabled = true;
                try {
                    var data = await global.Companion.request(
                        '/api/companion/conversations/' + conversationId,
                        global.Companion.jsonOptions('PATCH', { title: nextTitle.trim() })
                    );
                    renderThreadOptions(data.conversations || threadsList, conversationId);
                } catch (error) {
                    toastThreadError(error);
                } finally {
                    renameThreadBtn.disabled = false;
                }
            });
        }
        if (archiveThreadBtn) {
            archiveThreadBtn.addEventListener('click', async function () {
                closeThreadMore();
                if (!conversationId || archiveThreadBtn.disabled) return;
                if (global.confirm && !global.confirm('归档后这段对话会从话题列表收起（消息记录仍保留在数据库里）。确定归档吗？')) return;
                archiveThreadBtn.disabled = true;
                try {
                    var data = await global.Companion.request(
                        '/api/companion/conversations/' + conversationId,
                        global.Companion.jsonOptions('PATCH', { is_archived: true })
                    );
                    var rest = data.conversations || [];
                    if (rest.length) {
                        conversationId = rest[0].id;
                        renderThreadOptions(rest, conversationId);
                    } else {
                        var created = await global.Companion.request(
                            '/api/companion/conversations',
                            global.Companion.jsonOptions('POST', { title: '新对话' })
                        );
                        conversationId = created.conversation.id;
                        renderThreadOptions(created.conversations || [], conversationId);
                    }
                    render([]);
                    root.dataset.loaded = '1';
                    global.Companion.toast('已归档这段对话');
                } catch (error) {
                    toastThreadError(error);
                } finally {
                    archiveThreadBtn.disabled = false;
                }
            });
        }

        var controller = {
            load: load,
            send: send,
            getMessages: function () { return state.messages.slice(); },
            getConversationId: function () { return conversationId; }
        };
        root.companionChat = controller;
        syncMode();
        syncBlindButton();
        if (urls.autoload !== '0') load(false);
        return controller;
    }

    function mountAll() {
        document.querySelectorAll('[data-companion-chat]').forEach(function (root) {
            mount(root);
        });
    }

    document.addEventListener('DOMContentLoaded', function () {
        mountAll();
        var toggle = document.getElementById('companion-post-toggle');
        var panel = document.getElementById('companion-post-panel');

        function closePanel() {
            if (!panel || !toggle) return;
            panel.hidden = true;
            toggle.setAttribute('aria-expanded', 'false');
        }

        if (toggle && panel) {
            toggle.addEventListener('click', function () {
                var opening = panel.hidden;
                panel.hidden = !opening;
                toggle.setAttribute('aria-expanded', opening ? 'true' : 'false');
                if (opening) {
                    var root = panel.querySelector('[data-companion-chat]');
                    if (root && root.companionChat) root.companionChat.load(false);
                    panel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
                }
            });
        }
        document.querySelectorAll('[data-companion-panel-close]').forEach(function (button) {
            button.addEventListener('click', closePanel);
        });

        var exclusionButton = document.getElementById('companion-exclusion-toggle');
        if (exclusionButton) {
            exclusionButton.addEventListener('click', async function () {
                var nextExcluded = exclusionButton.dataset.excluded !== '1';
                exclusionButton.disabled = true;
                try {
                    var data = await global.Companion.request(
                        exclusionButton.dataset.exclusionUrl,
                        global.Companion.jsonOptions('POST', {
                            post_id: Number(exclusionButton.dataset.postId),
                            excluded: nextExcluded
                        }));
                    exclusionButton.dataset.excluded = data.excluded ? '1' : '0';
                    exclusionButton.setAttribute('aria-pressed', data.excluded ? 'true' : 'false');
                    exclusionButton.textContent = data.excluded ? '恢复长期理解' : '不用于长期理解';
                    global.Companion.toast(data.excluded
                        ? '这篇仍可以和' + displayName + '聊，但不再进入长期画像和自动检索'
                        : '已恢复纳入长期理解范围');
                } catch (error) {
                    global.Companion.toast(error.message, 'error');
                } finally {
                    exclusionButton.disabled = false;
                }
            });
        }
    });

    global.CompanionChat = { mount: mount, mountAll: mountAll };
})(window);
