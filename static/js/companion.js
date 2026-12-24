(function (global) {
    'use strict';

    function request(url, options) {
        options = options || {};
        return global.AppHttp.request(url, Object.assign({
            silent: true,
            acceptErrors: true
        }, options)).then(async function (response) {
            var data = await response.json().catch(function () { return {}; });
            if (!response.ok || !data.success) {
                var error = new Error(data.error || ('请求失败（HTTP ' + response.status + '）'));
                error.status = response.status;
                error.data = data;
                throw error;
            }
            return data;
        });
    }

    function jsonOptions(method, data, timeout) {
        return {
            method: method,
            headers: {
                'Content-Type': 'application/json',
                'Accept': 'application/json',
                'X-CSRFToken': global.AppHttp.getCsrfToken()
            },
            body: JSON.stringify(data === undefined ? {} : data),
            timeout: timeout === undefined ? 20000 : timeout
        };
    }

    function toast(message, type) {
        if (typeof global.showAppToast === 'function') {
            global.showAppToast(message, type || 'success');
        }
    }

    function element(tag, className, text) {
        var node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined && text !== null) node.textContent = text;
        return node;
    }

    function renderMessages(messages, container, options) {
        if (!container) return;
        options = options || {};
        container.textContent = '';
        if (!messages || !messages.length) {
            var empty = element('div', 'companion-chat-empty');
            empty.appendChild(element('strong', '', options.emptyTitle || '这里还很安静'));
            empty.appendChild(element('p', '', options.emptyText || '从一句话开始就好。'));
            container.appendChild(empty);
            return;
        }

        messages.forEach(function (message) {
            var item = element('div', 'companion-message is-' + message.role);
            var role = element('span', 'companion-message-role', message.role === 'user' ? '我' : '伴侣');
            var content = element('div', 'companion-message-content', message.content);
            item.appendChild(role);
            item.appendChild(content);

            if (message.role === 'assistant' && message.sources && message.sources.length) {
                var details = element('details', 'companion-message-sources');
                details.appendChild(element('summary', '', '参考了 ' + message.sources.length + ' 篇相关记录'));
                var links = element('div', 'companion-source-links');
                message.sources.forEach(function (source) {
                    var link = element('a', '', source.title || '未命名记录');
                    link.href = source.url;
                    links.appendChild(link);
                });
                details.appendChild(links);
                item.appendChild(details);
            }
            container.appendChild(item);
        });
        container.scrollTop = container.scrollHeight;
    }

    function appendMessageNode(container, role, text, extraClass) {
        var item = element('div', 'companion-message is-' + role + (extraClass ? ' ' + extraClass : ''));
        item.appendChild(element('span', 'companion-message-role', role === 'user' ? '我' : '伴侣'));
        item.appendChild(element('div', 'companion-message-content', text));
        container.appendChild(item);
        container.scrollTop = container.scrollHeight;
        return item;
    }

    function bindProfile(root) {
        if (!root) return null;
        if (root.companionProfile) return root.companionProfile;

        var urls = root.dataset;
        var contentEl = root.querySelector('[data-profile-content]');
        var metaEl = root.querySelector('[data-profile-meta]');
        var statusEl = root.querySelector('[data-profile-status]');
        var badgeEl = root.querySelector('[data-profile-badge]');
        var button = root.querySelector('[data-profile-generate]');
        var sourcesBox = root.querySelector('[data-profile-sources]');
        var sourceLinks = root.querySelector('[data-profile-source-links]');
        var timer = null;
        var stopped = false;

        function clearTimer() {
            if (timer) global.clearTimeout(timer);
            timer = null;
        }

        function apply(profile, customStatus) {
            if (!profile) return;
            var busy = profile.status === 'pending' || profile.status === 'running';
            root.dataset.profileStatus = profile.status || 'empty';

            if (badgeEl) {
                badgeEl.textContent = busy ? '正在归纳'
                    : profile.content && profile.is_stale ? '有新线索待并入'
                    : profile.content ? '最近理解' : '等待认识你';
                badgeEl.classList.toggle('is-stale', Boolean(profile.content && profile.is_stale));
            }
            if (button) {
                button.disabled = busy;
                button.textContent = busy ? '正在归纳…'
                    : profile.content ? (profile.is_stale ? '更新完整画像' : '重新归纳画像')
                    : '生成我的完整画像';
            }
            if (contentEl) {
                contentEl.textContent = '';
                if (profile.content_html) {
                    contentEl.innerHTML = profile.content_html;
                } else {
                    var empty = element('div', 'companion-profile-empty');
                    empty.appendChild(element('p', '', '我还在慢慢认识你。'));
                    empty.appendChild(element('p', '', '写几篇日常记录，或先和我聊聊最近在意的事，再来生成完整画像。'));
                    contentEl.appendChild(empty);
                }
            }
            if (metaEl) {
                if (profile.content) {
                    metaEl.textContent = '综合了 ' + (profile.source_count || 0) + ' 篇来源记录'
                        + (profile.decision_count ? '、' + profile.decision_count + ' 段选择经历' : '')
                        + (profile.updated_at ? ' · 更新于 ' + String(profile.updated_at).slice(0, 10) : '');
                } else {
                    metaEl.textContent = '';
                }
            }
            if (sourcesBox && sourceLinks) {
                sourcesBox.hidden = !profile.sources || !profile.sources.length;
                sourceLinks.textContent = '';
                (profile.sources || []).forEach(function (source) {
                    var link = element('a', '', source.title || '未命名记录');
                    link.href = source.url;
                    sourceLinks.appendChild(link);
                });
            }
            if (statusEl) {
                if (customStatus) statusEl.textContent = customStatus;
                else if (busy) statusEl.textContent = '正在把你的日常线索、内在拉扯和选择经历放在一起重新理解…';
                else if (profile.status === 'failed') statusEl.textContent = profile.error || '这次归纳没有完成，可以稍后重试。';
                else if (profile.content && profile.is_stale) statusEl.textContent = '最近有了新的记录或纠正，上面保留的是上一版完整画像。';
                else statusEl.textContent = '';
            }

            clearTimer();
            if (busy && !stopped) {
                timer = global.setTimeout(function () { refresh(true); }, 1800);
            }
        }

        async function refresh(fromPoll) {
            try {
                var data = await request(urls.profileUrl);
                apply(data.profile);
            } catch (error) {
                if (statusEl) statusEl.textContent = error.message;
                if (fromPoll && !stopped) timer = global.setTimeout(function () { refresh(true); }, 5000);
            }
        }

        if (button) {
            button.addEventListener('click', async function () {
                clearTimer();
                button.disabled = true;
                statusEl.textContent = '正在加入画像归纳任务…';
                try {
                    var data = await request(urls.generateUrl, jsonOptions('POST', {}));
                    apply(data.profile, data.requested
                        ? '正在重新理解你，完成后这里会自动更新。'
                        : '画像任务已经在进行中了，完成后会自动更新。');
                    timer = global.setTimeout(function () { refresh(true); }, 1200);
                } catch (error) {
                    button.disabled = false;
                    statusEl.textContent = error.message;
                }
            });
        }

        var controller = {
            refresh: function () { return refresh(false); },
            stop: function () { stopped = true; clearTimer(); }
        };
        root.companionProfile = controller;
        refresh(false);
        return controller;
    }

    global.Companion = {
        request: request,
        jsonOptions: jsonOptions,
        toast: toast,
        element: element,
        renderMessages: renderMessages,
        appendMessageNode: appendMessageNode,
        bindProfile: bindProfile
    };
})(window);
