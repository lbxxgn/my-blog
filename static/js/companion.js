(function () {
    'use strict';

    function init() {
        var page = document.getElementById('companion-page');
        if (!page) return;
        var urls = page.dataset;
        var selectedPostId = Number(urls.selectedPostId) || null;

        function toast(message, type) {
            if (window.showAppToast) window.showAppToast(message, type || 'success');
        }

        async function request(url, options) {
            options = options || {};
            var response = await AppHttp.request(url, Object.assign({
                silent: true,
                acceptErrors: true
            }, options));
            var data = await response.json();
            if (!response.ok || !data.success) {
                throw new Error(data.error || ('请求失败（HTTP ' + response.status + '）'));
            }
            return data;
        }

        function jsonOptions(method, data, timeout) {
            return {
                method: method,
                headers: {
                    'Content-Type': 'application/json',
                    'Accept': 'application/json',
                    'X-CSRFToken': AppHttp.getCsrfToken()
                },
                body: data === undefined ? undefined : JSON.stringify(data),
                timeout: timeout === undefined ? 20000 : timeout
            };
        }

        var settingsForm = document.getElementById('companion-settings-form');
        if (settingsForm) {
            settingsForm.addEventListener('submit', async function (event) {
                event.preventDefault();
                var status = document.getElementById('companion-settings-status');
                var button = settingsForm.querySelector('button[type="submit"]');
                button.disabled = true;
                status.textContent = '正在保存…';
                try {
                    await request(urls.settingsUrl, jsonOptions('POST', {
                        enabled: settingsForm.elements.enabled.checked,
                        include_private: settingsForm.elements.include_private.checked,
                        include_unpublished: settingsForm.elements.include_unpublished.checked
                    }));
                    window.location.reload();
                } catch (error) {
                    status.textContent = error.message;
                    button.disabled = false;
                }
            });
        }

        var postSelect = document.getElementById('companion-post-select');
        if (postSelect) {
            postSelect.addEventListener('change', function () {
                if (postSelect.value) {
                    window.location.href = urls.pageUrl + '?post_id=' + encodeURIComponent(postSelect.value);
                }
            });
        }

        var messagesEl = document.getElementById('companion-messages');
        var startButton = document.getElementById('companion-start');
        var chatForm = document.getElementById('companion-chat-form');
        var chatStatus = document.getElementById('companion-chat-status');
        var sendButton = document.getElementById('companion-send');

        function renderMessages(messages, container) {
            container = container || messagesEl;
            if (!container) return;
            container.textContent = '';
            if (!messages.length) {
                var empty = document.createElement('p');
                empty.className = 'companion-empty';
                empty.textContent = container.id === 'companion-general-messages'
                    ? '还没有连续对话。写下最近在想的一件事，伴侣会结合相关历史记录回应。'
                    : '还没有对话。可以让伴侣先读这篇，也可以直接写下你的想法。';
                container.appendChild(empty);
                return;
            }
            messages.forEach(function (message) {
                var item = document.createElement('div');
                item.className = 'companion-message is-' + message.role;
                var role = document.createElement('span');
                role.className = 'companion-message-role';
                role.textContent = message.role === 'user' ? '我' : '伴侣';
                var content = document.createElement('div');
                content.textContent = message.content;
                item.appendChild(role);
                item.appendChild(content);
                if (message.role === 'assistant' && message.sources && message.sources.length) {
                    var sources = document.createElement('div');
                    sources.className = 'companion-message-sources';
                    var label = document.createElement('span');
                    label.textContent = '参考的记录';
                    sources.appendChild(label);
                    message.sources.forEach(function (source) {
                        var link = document.createElement('a');
                        link.href = source.url;
                        link.textContent = source.title || '未命名记录';
                        sources.appendChild(link);
                    });
                    item.appendChild(sources);
                }
                container.appendChild(item);
            });
            container.scrollTop = container.scrollHeight;
        }

        function setChatBusy(busy, text) {
            if (startButton) startButton.disabled = busy || !selectedPostId;
            if (sendButton) sendButton.disabled = busy || !selectedPostId;
            if (chatStatus) chatStatus.textContent = text || '';
        }

        async function loadConversation() {
            if (!selectedPostId || !messagesEl) return;
            try {
                var data = await request(urls.conversationUrl + '?post_id=' + selectedPostId);
                renderMessages(data.messages || []);
                if (startButton && data.messages && data.messages.length) {
                    startButton.textContent = '已读过这篇';
                    startButton.disabled = true;
                }
            } catch (error) {
                messagesEl.textContent = '';
                var item = document.createElement('p');
                item.className = 'companion-empty';
                item.textContent = error.message;
                messagesEl.appendChild(item);
            }
        }

        async function sendConversation(message) {
            if (!selectedPostId) return;
            var mode = document.getElementById('companion-mode').value;
            setChatBusy(true, '伴侣正在阅读和组织回应…');
            try {
                var data = await request(urls.conversationUrl, jsonOptions('POST', {
                    post_id: selectedPostId,
                    message: message,
                    mode: mode
                }, 0));
                renderMessages(data.messages || []);
                if (startButton) {
                    startButton.textContent = '已读过这篇';
                    startButton.disabled = true;
                }
                var input = document.getElementById('companion-message');
                if (input && message) input.value = '';
                setChatBusy(false, '');
                if (startButton) startButton.disabled = true;
            } catch (error) {
                setChatBusy(false, error.message);
            }
        }

        if (startButton) {
            startButton.addEventListener('click', function () {
                sendConversation('');
            });
        }
        if (chatForm) {
            chatForm.addEventListener('submit', function (event) {
                event.preventDefault();
                var input = document.getElementById('companion-message');
                var message = input.value.trim();
                if (!message) {
                    input.focus();
                    return;
                }
                sendConversation(message);
            });
        }

        var generalMessagesEl = document.getElementById('companion-general-messages');
        var generalChatForm = document.getElementById('companion-general-chat-form');
        var generalSendButton = document.getElementById('companion-general-send');
        var generalChatStatus = document.getElementById('companion-general-chat-status');

        function setGeneralChatBusy(busy, text) {
            if (generalSendButton) generalSendButton.disabled = busy;
            if (generalChatStatus) generalChatStatus.textContent = text || '';
        }

        async function loadGeneralConversation() {
            if (!generalMessagesEl) return;
            try {
                var data = await request(urls.generalConversationUrl);
                renderMessages(data.messages || [], generalMessagesEl);
            } catch (error) {
                generalMessagesEl.textContent = '';
                var item = document.createElement('p');
                item.className = 'companion-empty';
                item.textContent = error.message;
                generalMessagesEl.appendChild(item);
            }
        }

        if (generalChatForm) {
            generalChatForm.addEventListener('submit', async function (event) {
                event.preventDefault();
                var input = document.getElementById('companion-general-message');
                var message = input.value.trim();
                if (!message) {
                    input.focus();
                    return;
                }
                setGeneralChatBusy(true, '伴侣正在寻找相关记录并组织回应…');
                try {
                    var data = await request(urls.generalConversationUrl, jsonOptions('POST', {
                        message: message,
                        mode: document.getElementById('companion-general-mode').value
                    }, 0));
                    renderMessages(data.messages || [], generalMessagesEl);
                    input.value = '';
                    setGeneralChatBusy(false, '');
                } catch (error) {
                    setGeneralChatBusy(false, error.message);
                }
            });
        }

        var bootstrapButton = document.getElementById('companion-bootstrap');
        if (bootstrapButton) {
            bootstrapButton.addEventListener('click', async function () {
                var status = document.getElementById('companion-bootstrap-status');
                bootstrapButton.disabled = true;
                status.textContent = '正在加入分析任务…';
                try {
                    var data = await request(urls.bootstrapUrl, jsonOptions('POST', {}));
                    status.textContent = data.queued
                        ? '已加入 ' + data.queued + ' 篇记录的分析任务。AI 分析需要一些时间，稍后刷新页面查看。'
                        : '最近记录都已分析，或已有任务正在等待处理。';
                } catch (error) {
                    status.textContent = error.message;
                } finally {
                    bootstrapButton.disabled = false;
                }
            });
        }

        var reviewButton = document.getElementById('companion-review-generate');
        var reviewStatus = document.getElementById('companion-review-status');
        var reviewPollTimer = null;

        async function pollReview() {
            try {
                var data = await request(urls.reviewUrl);
                var review = data.review;
                if (!review || review.status === 'pending' || review.status === 'running') {
                    reviewStatus.textContent = '正在阅读本月记录并生成回顾…';
                    reviewPollTimer = window.setTimeout(pollReview, 1500);
                    return;
                }
                if (review.status === 'done') {
                    reviewStatus.textContent = '本月回顾已生成，正在刷新…';
                    window.setTimeout(function () { window.location.reload(); }, 400);
                    return;
                }
                reviewStatus.textContent = review.error || '生成失败，请稍后重试';
                reviewButton.disabled = false;
            } catch (error) {
                reviewStatus.textContent = error.message;
                reviewButton.disabled = false;
            }
        }

        if (reviewButton) {
            reviewButton.addEventListener('click', async function () {
                if (reviewPollTimer) window.clearTimeout(reviewPollTimer);
                reviewButton.disabled = true;
                reviewStatus.textContent = '正在加入月度回顾任务…';
                try {
                    await request(urls.reviewGenerateUrl, jsonOptions('POST', {}));
                    await pollReview();
                } catch (error) {
                    reviewStatus.textContent = error.message;
                    reviewButton.disabled = false;
                }
            });
            var currentReview = document.getElementById('companion-current-review');
            if (currentReview && currentReview.dataset.reviewStatus === 'pending') {
                reviewButton.disabled = true;
                pollReview();
            }
        }

        document.querySelectorAll('[data-memory-status]').forEach(function (button) {
            button.addEventListener('click', async function () {
                var card = button.closest('[data-memory-id]');
                var memoryId = card.dataset.memoryId;
                var status = button.dataset.memoryStatus;
                card.querySelectorAll('button').forEach(function (item) { item.disabled = true; });
                try {
                    await request(urls.memoryUrl + '/' + memoryId, jsonOptions('PATCH', { status: status }));
                    if (status === 'rejected') {
                        card.remove();
                    } else {
                        card.className = 'companion-memory is-' + status;
                        var label = card.querySelector('.companion-memory-status');
                        label.textContent = status === 'confirmed' ? '已确认' : '过去的理解';
                        toast(status === 'confirmed' ? '已记住你的确认' : '已标记为过去的理解');
                    }
                } catch (error) {
                    toast(error.message, 'error');
                } finally {
                    if (card.isConnected) {
                        card.querySelectorAll('button').forEach(function (item) { item.disabled = false; });
                    }
                }
            });
        });

        document.querySelectorAll('[data-memory-delete]').forEach(function (button) {
            button.addEventListener('click', async function () {
                if (!window.confirm('确定删除这条理解及其原文关联吗？原始记录不会被删除。')) return;
                var card = button.closest('[data-memory-id]');
                try {
                    await request(urls.memoryUrl + '/' + card.dataset.memoryId, jsonOptions('DELETE'));
                    card.remove();
                    toast('这条理解已删除');
                } catch (error) {
                    toast(error.message, 'error');
                }
            });
        });

        loadConversation();
        loadGeneralConversation();
    }

    document.addEventListener('DOMContentLoaded', init);
})();
