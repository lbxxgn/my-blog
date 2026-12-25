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

    function assistantDisplayName() {
        var root = document.querySelector('[data-companion-name]');
        var value = root && root.getAttribute('data-companion-name');
        return (value || '').trim() || '伴侣';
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

    function buildSourceDetails(sources, label) {
        var details = element('details', 'companion-message-sources');
        details.appendChild(element('summary', '', label || ('参考了 ' + sources.length + ' 篇相关记录')));
        var links = element('div', 'companion-source-links');
        sources.forEach(function (source) {
            var link = element('a', '', source.title || '未命名记录');
            link.href = source.url;
            links.appendChild(link);
        });
        details.appendChild(links);
        return details;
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

        var feedbackUrl = options.proactiveFeedbackUrl || '/api/companion/proactive/feedback';
        var milestoneLabels = {
            decision: '里程碑 · 你的选择',
            review: '里程碑 · 现实回看',
            insight: '里程碑 · 新理解',
            experiment: '里程碑 · 小实验'
        };

        messages.forEach(function (message) {
            var meta = message.meta || {};
            var kind = message.kind || 'message';
            var item = element('div', 'companion-message is-' + message.role);

            if (kind === 'milestone') {
                item.classList.add('is-milestone');
                item.appendChild(element('span', 'companion-message-role', milestoneLabels[meta.milestone_type] || '里程碑 · 一起记下的'));
                var box = element('div', 'companion-milestone-box');
                if (meta.title) box.appendChild(element('strong', 'companion-milestone-title', meta.title));
                box.appendChild(element('div', 'companion-message-content', message.content));
                if (meta.url) {
                    var link = element('a', 'companion-milestone-link', '打开详情 ↗');
                    link.href = meta.url;
                    box.appendChild(link);
                }
                item.appendChild(box);
            } else if (kind === 'proactive') {
                item.classList.add('is-proactive');
                var label = element('span', 'companion-message-role', assistantDisplayName() + ' · 主动接回');
                item.appendChild(label);
                if (meta.generated_at) {
                    item.appendChild(element('span', 'companion-message-time-note', '发于 ' + String(meta.generated_at).slice(5, 16)));
                }
                item.appendChild(element('div', 'companion-message-content', message.content));
                if (message.sources && message.sources.length) item.appendChild(buildSourceDetails(message.sources));
                var actions = element('div', 'companion-proactive-actions');
                var lessButton = element('button', 'companion-less-topic-btn', '少提这个');
                lessButton.type = 'button';
                lessButton.addEventListener('click', async function () {
                    lessButton.disabled = true;
                    try {
                        await request(feedbackUrl, jsonOptions('POST', { message_id: message.id, action: 'less' }));
                        lessButton.textContent = '好，这个我会少提';
                        lessButton.disabled = true;
                        toast('已降低这个话题的主动提及频率，并记为你的相处规则');
                    } catch (error) {
                        lessButton.disabled = false;
                        toast(error.message, 'error');
                    }
                });
                actions.appendChild(lessButton);
                item.appendChild(actions);
            } else {
                var roleText = message.role === 'user' ? '我' : (
                    meta.blind ? assistantDisplayName() + ' · 双视角' : assistantDisplayName()
                );
                item.appendChild(element('span', 'companion-message-role', roleText));
                if (message.role === 'assistant' && meta.blind && meta.blind.reply) {
                    item.classList.add('has-dual');
                    var wrap = element('div', 'companion-dual-wrap');
                    var grid = element('div', 'companion-dual-grid');
                    var fullCol = element('div', 'companion-dual-col');
                    fullCol.appendChild(element('span', 'companion-dual-label', '熟悉你的视角'));
                    fullCol.appendChild(element('div', 'companion-message-content', message.content));
                    if (message.sources && message.sources.length) fullCol.appendChild(buildSourceDetails(message.sources));
                    var blindCol = element('div', 'companion-dual-col is-blind');
                    blindCol.appendChild(element('span', 'companion-dual-label', '不带过去印象'));
                    blindCol.appendChild(element('div', 'companion-message-content', meta.blind.reply));
                    if (meta.blind.sources && meta.blind.sources.length) {
                        blindCol.appendChild(buildSourceDetails(meta.blind.sources, '盲评参考了 ' + meta.blind.sources.length + ' 篇原始片段'));
                    }
                    grid.appendChild(fullCol);
                    grid.appendChild(blindCol);
                    wrap.appendChild(grid);
                    if (meta.blind.comparison) {
                        var comp = element('div', 'companion-blind-comparison');
                        comp.appendChild(element('strong', '', '两种视角的分歧与取舍'));
                        comp.appendChild(element('p', '', meta.blind.comparison));
                        wrap.appendChild(comp);
                    }
                    item.appendChild(wrap);
                } else {
                    item.appendChild(element('div', 'companion-message-content', message.content));
                    if (message.role === 'assistant' && message.sources && message.sources.length) {
                        item.appendChild(buildSourceDetails(message.sources));
                    }
                }
                if (message.role === 'assistant' && meta.memory_actions && meta.memory_actions.length) {
                    item.appendChild(buildMemoryActionsNote(meta.memory_actions));
                }
            }

            if (message.role === 'assistant' && kind === 'message') {
                item.appendChild(buildFeedbackBar(message, item));
            }

            if (message.role === 'assistant' && kind === 'message' && !options.compact) {
                var correctButton = element('button', 'companion-bubble-correct', '这句理解偏了');
                correctButton.type = 'button';
                item.appendChild(correctButton);
                correctButton.addEventListener('click', function () {
                    if (item.querySelector('.companion-bubble-correct-form')) return;
                    correctButton.hidden = true;
                    var form = element('form', 'companion-bubble-correct-form');
                    var input = document.createElement('textarea');
                    input.rows = 2;
                    input.maxLength = 2000;
                    input.placeholder = '一句话说说哪里不对、以前不是这样或现在已经变了…';
                    input.required = true;
                    var ruleLabel = element('label', 'companion-bubble-rule-check');
                    var ruleCheck = document.createElement('input');
                    ruleCheck.type = 'checkbox';
                    ruleCheck.name = 'also_rule';
                    ruleLabel.appendChild(ruleCheck);
                    ruleLabel.appendChild(document.createTextNode(' 同时作为以后的相处规则（以后类似时候也别这样回应）'));
                    var submit = element('button', 'btn btn-sm btn-primary', '记住纠正');
                    submit.type = 'submit';
                    form.appendChild(input);
                    form.appendChild(ruleLabel);
                    form.appendChild(submit);
                    item.appendChild(form);
                    input.focus();
                    form.addEventListener('submit', async function (event) {
                        event.preventDefault();
                        submit.disabled = true;
                        try {
                            await request('/api/companion/assertions', jsonOptions('POST', {
                                content: input.value,
                                kind: 'correction',
                                suppressed_content: String(message.content || '').slice(0, 800),
                                reason_type: 'user_feedback',
                                also_rule: ruleCheck.checked
                            }));
                            form.remove();
                            correctButton.textContent = '已记住你的纠正';
                            correctButton.hidden = false;
                            correctButton.disabled = true;
                            toast(ruleCheck.checked ? '已记住纠正、AI 误读笔记和相处规则' : '已记住你的纠正，并写入 AI 误读自检笔记');
                        } catch (error) {
                            submit.disabled = false;
                            toast(error.message, 'error');
                        }
                    });
                });
            }
            container.appendChild(item);
        });
        container.scrollTop = container.scrollHeight;
    }

    function buildMemoryActionsNote(actions) {
        var wrap = element('div', 'companion-memory-action-note');
        var shown = actions.slice(0, 3);
        shown.forEach(function (act, idx) {
            if (act.action === 'recall') return;
            var prefix = '刚记下';
            if (act.action === 'update') prefix = '更新了记忆';
            else if (act.action === 'forget') prefix = '已忘掉';
            else if (act.created === false) prefix = '记起已有';
            var piece = (idx ? ' · ' : '') + prefix + (act.content ? '：' + String(act.content).slice(0, 48) : '');
            wrap.appendChild(document.createTextNode(piece));
        });
        return wrap;
    }

    function buildFeedbackBar(message, item) {
        var bar = element('div', 'companion-feedback-bar');
        var feedbackUrl = '/api/companion/messages/' + message.id + '/feedback';
        var upBtn = element('button', 'companion-feedback-btn' + (message.feedback === 'up' ? ' is-active' : ''));
        upBtn.type = 'button';
        var downBtn = element('button', 'companion-feedback-btn' + (message.feedback === 'down' ? ' is-active' : ''));
        downBtn.type = 'button';
        var statusNote = element('span', 'companion-feedback-status', '');

        function syncLabels() {
            upBtn.textContent = message.feedback === 'up' ? '✓ 已点赞' : '👍 这句好';
            upBtn.classList.toggle('is-active', message.feedback === 'up');
            downBtn.textContent = (message.meta && message.meta.rewritten_from)
                ? '再换一种说法' : '太套路了，重说';
        }
        syncLabels();

        upBtn.addEventListener('click', async function () {
            if (upBtn.disabled) return;
            var nextAction = message.feedback === 'up' ? 'clear' : 'up';
            upBtn.disabled = true;
            try {
                var res = await request(feedbackUrl, jsonOptions('POST', { action: nextAction }));
                message.feedback = nextAction === 'up' ? 'up' : '';
                syncLabels();
                if (nextAction === 'up' && res.toast) toast(res.toast);
            } catch (error) {
                toast(error.message, 'error');
            } finally {
                upBtn.disabled = false;
            }
        });

        downBtn.addEventListener('click', async function () {
            if (downBtn.disabled || message.role !== 'assistant') return;
            downBtn.disabled = true;
            upBtn.disabled = true;
            statusNote.textContent = '正在换一种说法重写…';
            try {
                var res = await request(feedbackUrl, jsonOptions('POST', { action: 'down' }, 0));
                var updated = res.message || {};
                message.content = updated.content || res.reply || message.content;
                message.meta = updated.meta || message.meta || {};
                message.feedback = 'down';
                var contentEl = item.querySelector('.companion-message-content');
                if (contentEl) contentEl.textContent = message.content;
                statusNote.textContent = '已重写并记下经验';
                syncLabels();
                toast(res.toast || '已重写，并把经验记进了相处规则');
            } catch (error) {
                statusNote.textContent = '';
                toast(error.message, 'error');
            } finally {
                downBtn.disabled = false;
                upBtn.disabled = false;
            }
        });

        bar.appendChild(upBtn);
        bar.appendChild(downBtn);
        bar.appendChild(statusNote);
        return bar;
    }

    function appendMessageNode(container, role, text, extraClass) {
        var item = element('div', 'companion-message is-' + role + (extraClass ? ' ' + extraClass : ''));
        item.appendChild(element('span', 'companion-message-role', role === 'user' ? '我' : assistantDisplayName()));
        item.appendChild(element('div', 'companion-message-content', text));
        container.appendChild(item);
        container.scrollTop = container.scrollHeight;
        return item;
    }

    function renderProfileParagraphs(container, profile) {
        container.textContent = '';
        if (profile.paragraphs && profile.paragraphs.length) {
            profile.paragraphs.forEach(function (paragraph) {
                var wrap = element('div', 'companion-portrait-paragraph');
                var body = element('div', 'companion-portrait-paragraph-text');
                body.innerHTML = paragraph.html || '';
                wrap.appendChild(body);
                if ((paragraph.sources && paragraph.sources.length)
                        || (paragraph.counter_sources && paragraph.counter_sources.length)
                        || (paragraph.notes && paragraph.notes.length)) {
                    var details = element('details', 'companion-paragraph-evidence');
                    var summary = '这段的依据';
                    if (paragraph.sources && paragraph.sources.length) summary += ' · ' + paragraph.sources.length + ' 篇记录';
                    if (paragraph.counter_sources && paragraph.counter_sources.length) summary += ' · ' + paragraph.counter_sources.length + ' 条反例';
                    details.appendChild(element('summary', '', summary));
                    (paragraph.notes || []).forEach(function (note) {
                        details.appendChild(element('p', 'companion-evidence-note', note));
                    });
                    [['sources', '支持依据', false], ['counter_sources', '保留的反例/边界', true]].forEach(function (group) {
                        var items = paragraph[group[0]] || [];
                        if (!items.length) return;
                        var links = element('div', 'companion-evidence-links' + (group[2] ? ' is-counter' : ''));
                        links.appendChild(element('strong', '', group[1]));
                        items.forEach(function (source) {
                            var link = element('a', '', source.title || '未命名记录');
                            link.href = source.url;
                            links.appendChild(link);
                        });
                        details.appendChild(links);
                    });
                    wrap.appendChild(details);
                }
                container.appendChild(wrap);
            });
        } else if (profile.content_html) {
            container.innerHTML = profile.content_html;
        } else {
            var empty = element('div', 'companion-profile-empty');
            empty.appendChild(element('p', '', '我还在慢慢认识你。'));
            empty.appendChild(element('p', '', '第一次生成时会先细读近期记录、排除噪声并核验反例。'));
            container.appendChild(empty);
        }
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
            if (contentEl) renderProfileParagraphs(contentEl, profile);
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

        async function startProfileRequest(allowBackfill) {
            clearTimer();
            button.disabled = true;
            statusEl.textContent = allowBackfill
                ? '正在准备证据层材料，首次会自动细读近 90 天记录…'
                : '正在加入画像归纳任务…';
            try {
                var data = await request(urls.generateUrl, jsonOptions('POST', {}));
                if (data.started_backfill && data.run) {
                    apply(data.profile, '先细读近期记录并区分你的原话与噪声，完成后会自动生成完整画像。');
                    button.disabled = true;
                    pollBackfill(data.run.id);
                    return;
                }
                apply(data.profile, data.requested
                    ? '正在基于用户原话、验证假设与反例重新理解你，完成后自动更新。'
                    : '画像任务已经在进行中了，完成后会自动更新。');
                timer = global.setTimeout(function () { refresh(true); }, 1200);
            } catch (error) {
                button.disabled = false;
                statusEl.textContent = error.message;
            }
        }

        async function pollBackfill(runId) {
            try {
                var data = await request(urls.understandingStatusUrl);
                var run = data.run;
                if (run && String(run.id) === String(runId) && (run.status === 'pending' || run.status === 'running')) {
                    var total = run.total_posts || 0;
                    statusEl.textContent = '正在细读近期记录（已处理 ' + (run.processed_posts || 0)
                        + (total ? '/' + total : '') + ' 篇，已区分噪声 ' + (run.noise_posts || 0) + ' 篇）…';
                    button.disabled = true;
                    timer = global.setTimeout(function () { pollBackfill(runId); }, 2000);
                    return;
                }
                if (run && run.status === 'failed') {
                    button.disabled = false;
                    statusEl.textContent = run.error || '前期回填失败，请到设置里查看详情后重试。';
                    return;
                }
                if (run && run.status === 'cancelled') {
                    button.disabled = false;
                    statusEl.textContent = '已取消本次回填，已处理的部分仍然保留。';
                    return;
                }
                startProfileRequest(false);
            } catch (error) {
                button.disabled = false;
                statusEl.textContent = error.message;
            }
        }

        if (button) {
            button.addEventListener('click', function () { startProfileRequest(true); });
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
