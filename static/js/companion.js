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
            if (message.id) item.setAttribute('data-message-id', String(message.id));

            if (kind === 'milestone') {
                item.classList.add('is-milestone');
                item.appendChild(element('span', 'companion-message-role', milestoneLabels[meta.milestone_type] || '里程碑 · 一起记下的'));
                var box = element('div', 'companion-milestone-box');
                if (meta.title) box.appendChild(element('strong', 'companion-milestone-title', meta.title));
                box.appendChild(assistantContentNode(message.content, message.content_html));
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
                item.appendChild(assistantContentNode(message.content, message.content_html));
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
                if (meta.reminder_id) {
                    var cancelRemBtn = element('button', 'companion-less-topic-btn', '取消这个提醒');
                    cancelRemBtn.type = 'button';
                    cancelRemBtn.addEventListener('click', async function () {
                        cancelRemBtn.disabled = true;
                        try {
                            await request('/api/agent/reminders/' + encodeURIComponent(meta.reminder_id), jsonOptions('PATCH', { status: 'cancelled' }));
                            cancelRemBtn.textContent = '已取消提醒';
                        } catch (error) {
                            cancelRemBtn.disabled = false;
                            toast(error.message, 'error');
                        }
                    });
                    actions.appendChild(cancelRemBtn);
                }
                item.appendChild(actions);
                if (meta.tool_actions && meta.tool_actions.length) {
                    var pCards = buildToolActionCards(meta.tool_actions);
                    if (pCards) item.appendChild(pCards);
                }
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
                    fullCol.appendChild(assistantContentNode(message.content, message.content_html));
                    if (message.sources && message.sources.length) fullCol.appendChild(buildSourceDetails(message.sources));
                    var blindCol = element('div', 'companion-dual-col is-blind');
                    blindCol.appendChild(element('span', 'companion-dual-label', '不带过去印象'));
                    blindCol.appendChild(assistantContentNode(meta.blind.reply, meta.blind.reply_html));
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
                    item.appendChild(message.role === 'assistant'
                        ? assistantContentNode(message.content, message.content_html)
                        : element('div', 'companion-message-content', message.content));
                    if (message.role === 'user' && Array.isArray(meta.images) && meta.images.length) {
                        item.appendChild(buildUserImagesBlock(meta.images));
                    }
                    if (message.role === 'assistant' && message.sources && message.sources.length) {
                        item.appendChild(buildSourceDetails(message.sources));
                    }
                }
                if (message.role === 'assistant' && meta.memory_actions && meta.memory_actions.length) {
                    item.appendChild(buildMemoryActionsNote(meta.memory_actions));
                }
                if (message.role === 'assistant' && meta.tool_actions && meta.tool_actions.length) {
                    var actionCards = buildToolActionCards(meta.tool_actions);
                    if (actionCards) item.appendChild(actionCards);
                }
                if (message.role === 'assistant' && meta.tool_trace && meta.tool_trace.length) {
                    item.appendChild(buildToolTraceDetails(meta.tool_trace));
                }
                if (message.role === 'assistant' && meta.partial) {
                    var partialBar = element('div', 'companion-partial-bar');
                    partialBar.appendChild(element('span', '', '回复曾中途断开，这是已保留的内容。'));
                    var contBtn = element('button', 'btn btn-sm companion-continue-btn', '接着写完');
                    contBtn.type = 'button';
                    contBtn.addEventListener('click', function () {
                        item.dispatchEvent(new global.CustomEvent('companion:continue', { bubbles: true }));
                    });
                    partialBar.appendChild(contBtn);
                    item.appendChild(partialBar);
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

    function buildUserImagesBlock(images) {
        var wrap = element('div', 'companion-user-images');
        images.slice(0, 6).forEach(function (it) {
            var url = (typeof it === 'string') ? it : (it && it.url);
            if (!url) return;
            var link = element('a', 'companion-user-image-link');
            link.href = url;
            link.target = '_blank';
            link.rel = 'noopener noreferrer';
            var img = element('img', 'companion-user-image');
            img.src = url;
            img.alt = '随附图片';
            img.loading = 'lazy';
            link.appendChild(img);
            wrap.appendChild(link);
        });
        return wrap;
    }

    function buildToolActionCards(actions) {
        var wrap = element('div', 'companion-tool-cards');
        var shown = 0;
        (actions || []).forEach(function (act) {
            if (!act || !act.action || shown >= 4) return;
            var kind = act.action;
            if (kind === 'save' || kind === 'update' || kind === 'forget' || kind === 'recall') return;
            var card = element('div', 'companion-tool-card');
            card.setAttribute('data-tool-action', kind);

            if (kind === 'propose_goal') {
                card.appendChild(element('div', 'companion-tool-card-text', '🎯 目标提案：' + (act.content || '')));
                var goalOps = element('div', 'companion-tool-card-ops');
                var okBtn = element('button', 'companion-tool-btn is-primary', '确认启用');
                var noBtn = element('button', 'companion-tool-btn', '忽略');
                okBtn.type = noBtn.type = 'button';
                async function handleGoal(approve) {
                    okBtn.disabled = noBtn.disabled = true;
                    try {
                        await request('/api/agent/goals/' + encodeURIComponent(act.id) + '/confirm', jsonOptions('POST', { approve: approve }));
                        card.textContent = '';
                        card.appendChild(element('div', 'companion-tool-card-text', approve ? '✓ 目标已启用' : '已忽略这个目标提案'));
                    } catch (error) {
                        okBtn.disabled = noBtn.disabled = false;
                        toast(error.message, 'error');
                    }
                }
                okBtn.addEventListener('click', function () { handleGoal(true); });
                noBtn.addEventListener('click', function () { handleGoal(false); });
                goalOps.appendChild(okBtn);
                goalOps.appendChild(noBtn);
                card.appendChild(goalOps);
            } else if (kind === 'reminder') {
                card.appendChild(element('div', 'companion-tool-card-text', '⏰ 提醒：' + (act.content || '')));
                var remOps = element('div', 'companion-tool-card-ops');
                var cancelBtn = element('button', 'companion-tool-btn', '取消提醒');
                cancelBtn.type = 'button';
                cancelBtn.addEventListener('click', async function () {
                    cancelBtn.disabled = true;
                    try {
                        await request('/api/agent/reminders/' + encodeURIComponent(act.id), jsonOptions('PATCH', { status: 'cancelled' }));
                        card.textContent = '';
                        card.appendChild(element('div', 'companion-tool-card-text', '已取消这条提醒（含后续周期）'));
                    } catch (error) {
                        cancelBtn.disabled = false;
                        toast(error.message, 'error');
                    }
                });
                remOps.appendChild(cancelBtn);
                card.appendChild(remOps);
            } else if (kind === 'draft') {
                var dRow = element('div', 'companion-tool-card-text', '📝 未发布草稿：' + (act.content || ''));
                card.appendChild(dRow);
                var dOps = element('div', 'companion-tool-card-ops');
                var dLink = element('a', 'companion-tool-btn is-link', '去编辑草稿');
                dLink.href = act.url || ('/admin/edit/' + act.id);
                dOps.appendChild(dLink);
                card.appendChild(dOps);
            } else if (kind === 'confirm_publish' && act.token) {
                card.appendChild(element('div', 'companion-tool-card-text', '🚀 待你确认发布：《' + (act.content || '') + '》（点确认后才会公开发布，30 分钟内有效）'));
                var pOps = element('div', 'companion-tool-card-ops');
                var pubBtn = element('button', 'companion-tool-btn is-primary', '确认发布');
                pubBtn.type = 'button';
                pubBtn.addEventListener('click', async function () {
                    pubBtn.disabled = true;
                    pubBtn.textContent = '正在发布…';
                    try {
                        var res = await request('/api/agent/confirmations/' + encodeURIComponent(act.token) + '/execute', jsonOptions('POST', {}));
                        card.textContent = '';
                        card.appendChild(element('div', 'companion-tool-card-text', '✓ ' + (res.message || '已公开发布') + '：'));
                        var link = element('a', 'companion-tool-inline-link', '查看文章 ↗');
                        link.href = res.post_url;
                        card.appendChild(link);
                    } catch (error) {
                        pubBtn.textContent = '确认已失效或已使用';
                        pubBtn.disabled = true;
                        toast(error.message, 'error');
                    }
                });
                pOps.appendChild(pubBtn);
                card.appendChild(pOps);
            } else if (kind === 'journal' || kind === 'update_doc' || kind === 'organize') {
                var label = kind === 'journal' ? '📒 已记入私密随记' : (kind === 'update_doc' ? '✏️ 已更新文档' : '🏷️ 已整理标签/分类');
                var line = element('div', 'companion-tool-card-text', label + (act.content ? '：' + String(act.content).slice(0, 36) : ''));
                card.appendChild(line);
                if (act.url) {
                    var viewLink = element('a', 'companion-tool-inline-link', '查看详情 ↗');
                    viewLink.href = act.url;
                    card.appendChild(viewLink);
                }
            } else {
                return;
            }
            wrap.appendChild(card);
            shown += 1;
        });
        return shown ? wrap : null;
    }

    function buildToolTraceDetails(trace) {
        var details = element('details', 'companion-tool-trace');
        details.appendChild(element('summary', '', '本次查找与处理过程（' + trace.length + ' 步）'));
        var list = element('ul', 'companion-tool-trace-list');
        trace.forEach(function (step) {
            if (!step) return;
            var ok = step.ok !== false;
            var li = element('li', ok ? 'is-ok' : 'is-fail', (ok ? '✓ ' : '· ') + (step.summary || '已处理'));
            list.appendChild(li);
        });
        details.appendChild(list);
        return details;
    }

    function assistantContentNode(text, html) {
        var node = element('div', 'companion-message-content is-markdown');
        if (typeof html === 'string' && html) node.innerHTML = html;
        else node.textContent = text || '';
        return node;
    }

    function fillRichContent(node, text, html) {
        if (!node) return;
        node.textContent = '';
        if (typeof html === 'string' && html) {
            node.classList.add('is-markdown');
            node.innerHTML = html;
        } else {
            node.classList.remove('is-markdown');
            node.textContent = text || '';
        }
    }

    function buildFeedbackBar(message, item) {
        var barWrap = element('div', 'companion-feedback-wrap');
        var bar = element('div', 'companion-feedback-bar');
        var feedbackUrl = '/api/companion/messages/' + message.id + '/feedback';
        var upBtn = element('button', 'companion-feedback-btn' + (message.feedback === 'up' ? ' is-active' : ''));
        upBtn.type = 'button';
        var downBtn = element('button', 'companion-feedback-btn' + (message.feedback === 'down' ? ' is-active' : ''));
        downBtn.type = 'button';
        var rewriteBtn = element('button', 'companion-feedback-btn companion-rewrite-btn');
        rewriteBtn.type = 'button';
        var statusNote = element('span', 'companion-feedback-status', '');

        var panel = element('div', 'companion-feedback-down-panel');
        panel.hidden = true;
        panel.appendChild(element('span', 'companion-feedback-panel-label', '哪里不合适（可选）：'));
        var reasons = ['太套路', '事实不对', '太长了', '语气不对'];
        var currentReason = (message.meta && message.meta.feedback_reason) || '';
        var chipButtons = [];
        reasons.forEach(function (label) {
            var chip = element('button', 'companion-feedback-chip' + (currentReason === label ? ' is-active' : ''), label);
            chip.type = 'button';
            chip.addEventListener('click', async function () {
                currentReason = currentReason === label ? '' : label;
                chipButtons.forEach(function (c) { c.classList.toggle('is-active', c === chip && currentReason === label); });
                try {
                    await request(feedbackUrl, jsonOptions('POST', { action: 'down', reason: currentReason }));
                    message.feedback = 'down';
                    syncLabels();
                    statusNote.textContent = '已记下原因';
                } catch (error) {
                    toast(error.message, 'error');
                }
            });
            chipButtons.push(chip);
            panel.appendChild(chip);
        });
        var panelHint = element('div', 'companion-feedback-panel-hint', '点踩只记录反馈、不改动原文；想换种说法点「重写这条」。');
        panel.appendChild(panelHint);

        function syncLabels() {
            upBtn.textContent = message.feedback === 'up' ? '✓ 已点赞' : '👍 这句好';
            upBtn.classList.toggle('is-active', message.feedback === 'up');
            downBtn.textContent = message.feedback === 'down' ? '👎 已点踩' : '👎 不太行';
            downBtn.classList.toggle('is-active', message.feedback === 'down');
            rewriteBtn.textContent = (message.meta && message.meta.rewritten_from) ? '再换一种说法' : '重写这条';
        }
        syncLabels();

        upBtn.addEventListener('click', async function () {
            if (upBtn.disabled) return;
            var nextAction = message.feedback === 'up' ? 'clear' : 'up';
            upBtn.disabled = true;
            try {
                var res = await request(feedbackUrl, jsonOptions('POST', { action: nextAction }));
                message.feedback = nextAction === 'up' ? 'up' : '';
                if (nextAction === 'up') panel.hidden = true;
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
            if (!panel.hidden && message.feedback === 'down') {
                panel.hidden = true;
                return;
            }
            panel.hidden = false;
            if (message.feedback === 'down') return;
            downBtn.disabled = true;
            try {
                var res = await request(feedbackUrl, jsonOptions('POST', { action: 'down' }));
                message.feedback = 'down';
                message.meta = (res.message && res.message.meta) || message.meta || {};
                syncLabels();
                statusNote.textContent = '已记下反馈';
            } catch (error) {
                toast(error.message, 'error');
            } finally {
                downBtn.disabled = false;
            }
        });

        rewriteBtn.addEventListener('click', async function () {
            if (rewriteBtn.disabled || message.role !== 'assistant') return;
            downBtn.disabled = true;
            upBtn.disabled = true;
            rewriteBtn.disabled = true;
            statusNote.textContent = '正在换一种说法重写…';
            try {
                var res = await request(feedbackUrl, jsonOptions('POST', { action: 'rewrite', reason: currentReason }, 0));
                var updated = res.message || {};
                message.content = updated.content || res.reply || message.content;
                message.content_html = updated.content_html || '';
                message.meta = updated.meta || message.meta || {};
                message.feedback = 'down';
                var contentEl = item.querySelector('.companion-message-content');
                if (contentEl) fillRichContent(contentEl, message.content, message.content_html || res.reply_html);
                statusNote.textContent = '已重写并记下经验';
                syncLabels();
                toast(res.toast || '已重写，并把经验记下了');
            } catch (error) {
                statusNote.textContent = '';
                toast(error.message, 'error');
            } finally {
                downBtn.disabled = false;
                upBtn.disabled = false;
                rewriteBtn.disabled = false;
            }
        });

        bar.appendChild(upBtn);
        bar.appendChild(downBtn);
        bar.appendChild(rewriteBtn);
        bar.appendChild(statusNote);
        barWrap.appendChild(bar);
        barWrap.appendChild(panel);
        return barWrap;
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
                container.appendChild(wrap);
            });
        } else if (profile.content_html) {
            container.innerHTML = profile.content_html;
        } else {
            var empty = element('div', 'companion-profile-empty');
            empty.appendChild(element('p', '', '我还在慢慢认识你。'));
            empty.appendChild(element('p', '', '点“生成我的完整画像”，我会把“我是谁”、记住的事和近期记录放在一起，写成一篇完整的你。'));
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
                    var summary = profile.material_summary
                        ? '主要参考：' + profile.material_summary
                        : '基于现有对话与资料整理';
                    metaEl.textContent = summary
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
                else if (busy) statusEl.textContent = '正在把你的资料、记忆和近期记录放在一起写成完整画像…';
                else if (profile.status === 'failed') statusEl.textContent = profile.error || '这次归纳没有完成，可以稍后重试。';
                else if (profile.content && profile.is_stale) statusEl.textContent = '最近有了新的资料、记忆或记录，上面保留的是上一版完整画像，点“更新完整画像”即可并入。';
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
        fillRichContent: fillRichContent,
        bindProfile: bindProfile
    };
})(window);
