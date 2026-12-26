(function (global) {
    'use strict';

    document.addEventListener('DOMContentLoaded', function () {
        var page = document.getElementById('companion-admin-page');
        if (!page || !global.Companion) return;
        var urls = page.dataset;
        var h = global.Companion.element;
        var profileRoot = page.querySelector('[data-companion-profile]');
        global.Companion.bindProfile(profileRoot);

        var tabButtons = Array.from(page.querySelectorAll('[data-admin-tab]'));
        var tabPanels = Array.from(page.querySelectorAll('[data-admin-tab-panel]'));
        function activateTab(name) {
            if (!tabPanels.length) return;
            var valid = tabPanels.some(function (panel) { return panel.dataset.adminTabPanel === name; });
            if (!valid) name = 'profile';
            tabPanels.forEach(function (panel) {
                panel.hidden = panel.dataset.adminTabPanel !== name;
            });
            tabButtons.forEach(function (button) {
                var active = button.dataset.adminTab === name;
                button.classList.toggle('is-active', active);
                button.setAttribute('aria-selected', active ? 'true' : 'false');
            });
            if (global.history && global.history.replaceState) {
                try { global.history.replaceState(null, '', '#' + name); } catch (error) { /* ignore */ }
            }
        }
        if (tabButtons.length) {
            tabButtons.forEach(function (button) {
                button.addEventListener('click', function () { activateTab(button.dataset.adminTab); });
            });
            var initialTab = String(global.location.hash || '').replace('#', '');
            activateTab(initialTab === 'memory' || initialTab === 'advanced' ? initialTab : 'profile');
        }

        function checkedValues(name) {
            return Array.from(page.querySelectorAll('input[name="' + name + '"]:checked'))
                .map(function (input) { return Number(input.value); });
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
                    await global.Companion.request(urls.settingsUrl, global.Companion.jsonOptions('POST', {
                        enabled: settingsForm.elements.enabled.checked,
                        include_private: settingsForm.elements.include_private.checked,
                        include_unpublished: settingsForm.elements.include_unpublished.checked,
                        proactive_enabled: settingsForm.elements.proactive_enabled.checked,
                        excluded_category_ids: checkedValues('excluded_category_ids'),
                        excluded_tag_ids: checkedValues('excluded_tag_ids'),
                        persona_prompt: settingsForm.elements.persona_prompt
                            ? settingsForm.elements.persona_prompt.value : '',
                        chat_thinking_level: settingsForm.elements.chat_thinking_level
                            ? settingsForm.elements.chat_thinking_level.value : 'auto',
                        chat_model: settingsForm.elements.chat_model
                            ? settingsForm.elements.chat_model.value : '',
                        preferred_name: settingsForm.elements.preferred_name
                            ? settingsForm.elements.preferred_name.value : '',
                        about_user: settingsForm.elements.about_user
                            ? settingsForm.elements.about_user.value : ''
                    }));
                    status.textContent = '已保存，正在刷新…';
                    global.setTimeout(function () { global.location.reload(); }, 300);
                } catch (error) {
                    status.textContent = error.message;
                    button.disabled = false;
                }
            });
        }

        var startButton = document.getElementById('companion-bootstrap');
        var cancelButton = document.getElementById('companion-backfill-cancel');
        var daysSelect = document.getElementById('companion-backfill-days');
        var progress = document.getElementById('companion-backfill-progress');
        var runStatus = document.getElementById('companion-bootstrap-status');
        var countsEl = document.getElementById('companion-understanding-counts');
        var noiseList = document.getElementById('companion-noise-posts');
        var excludedList = document.getElementById('companion-excluded-posts');
        var pollTimer = null;
        var wasActive = false;

        function renderPostActionList(container, items, mode) {
            if (!container) return;
            container.textContent = '';
            if (!items.length) {
                container.appendChild(h('p', 'companion-empty', mode === 'noise' ? '目前没有自动排除的噪声记录。' : '目前没有手动排除的记录。'));
                return;
            }
            items.forEach(function (item) {
                var row = h('div', 'companion-filter-item');
                var link = h('a', '', item.title || '未命名记录');
                link.href = item.url;
                row.appendChild(link);
                if (mode === 'noise' && item.noise_reason) row.appendChild(h('small', '', item.noise_reason));
                var button = h('button', 'btn btn-sm', mode === 'noise' ? '其实能代表我，重新分析' : '恢复纳入');
                button.type = 'button';
                button.addEventListener('click', async function () {
                    button.disabled = true;
                    try {
                        var url = mode === 'noise'
                            ? urls.reincludeTemplate.replace(/0$/, String(item.id))
                            : urls.exclusionUrl;
                        await global.Companion.request(
                            url,
                            global.Companion.jsonOptions('POST', mode === 'noise' ? {} : { post_id: item.id, excluded: false }));
                        global.Companion.toast(mode === 'noise' ? '已加入重新细读队列' : '已恢复纳入长期理解范围');
                        startUnderstandingPolling();
                    } catch (error) {
                        global.Companion.toast(error.message, 'error');
                        button.disabled = false;
                    }
                });
                row.appendChild(button);
                container.appendChild(row);
            });
        }

        function applyUnderstanding(data) {
            var run = data.run;
            var active = Boolean(run && (run.status === 'pending' || run.status === 'running'));
            if (cancelButton) cancelButton.hidden = !active;
            if (startButton) startButton.disabled = active;

            if (run) {
                var total = run.total_posts || 0;
                var done = Math.min(total || run.processed_posts || 0, run.processed_posts || 0);
                var percent = active && total ? Math.round(done * 100 / total) : (active ? 0 : 100);
                if (progress) progress.value = percent;
                if (runStatus) {
                    if (active) {
                        runStatus.textContent = '正在细读证据并推进批次：已处理 ' + (run.processed_posts || 0) + (total ? '/' + total : '')
                            + ' 篇；其中噪声 ' + (run.noise_posts || 0) + ' 篇，失败待下次重试 ' + (run.failed_posts || 0) + ' 篇。';
                    } else if (run.status === 'done') {
                        runStatus.textContent = '本轮回填已完成：处理 ' + (run.processed_posts || 0) + ' 篇，提取 '
                            + (run.observation_count || 0) + ' 条证据观察，排除噪声 ' + (run.noise_posts || 0) + ' 篇。随后会自动做反证核验和画像归纳。'
                            + (run.failed_posts ? '（有 ' + run.failed_posts + ' 篇本次失败，下次启动会重试。）' : '');
                    } else if (run.status === 'cancelled') {
                        runStatus.textContent = '已取消剩余批次；已经处理的 ' + (run.processed_posts || 0) + ' 篇仍然保留。';
                    } else {
                        runStatus.textContent = '回填未完成：' + (run.error || '请重试');
                    }
                }
            }

            var counts = data.counts || { hypotheses: {}, observation_posts: {} };
            var hyps = counts.hypotheses || {};
            var verifiedCount = (hyps.supported || 0) + (hyps.confirmed || 0) + (hyps.contested || 0);
            if (countsEl) {
                countsEl.textContent = '当前：证据观察 ' + (counts.observations || 0) + ' 条 · 可进入画像的模式 ' + verifiedCount
                    + ' 条 · 还在验证的假设 ' + (hyps.candidate || 0) + ' 条 · 正式断言 ' + (counts.assertions || 0) + ' 条';
            }
            renderPostActionList(noiseList, data.noise_posts || [], 'noise');
            renderPostActionList(excludedList, data.excluded_posts || [], 'excluded');

            if (pollTimer) global.clearTimeout(pollTimer);
            if (active) {
                wasActive = true;
                pollTimer = global.setTimeout(tickUnderstanding, 1800);
            } else if (wasActive) {
                wasActive = false;
                pollTimer = global.setTimeout(function () {
                    if (profileRoot && profileRoot.companionProfile) profileRoot.companionProfile.refresh();
                    tickUnderstanding();
                }, 3500);
            }
        }

        async function tickUnderstanding() {
            try {
                var data = await global.Companion.request(urls.understandingStatusUrl);
                applyUnderstanding(data);
            } catch (error) {
                if (runStatus) runStatus.textContent = error.message;
            }
        }

        function startUnderstandingPolling() {
            if (pollTimer) global.clearTimeout(pollTimer);
            tickUnderstanding();
        }

        if (startButton) {
            startButton.addEventListener('click', async function () {
                startButton.disabled = true;
                runStatus.textContent = '正在创建回填批次…';
                try {
                    await global.Companion.request(urls.bootstrapUrl, global.Companion.jsonOptions('POST', {
                        days: Number(daysSelect ? daysSelect.value : 90)
                    }));
                    startUnderstandingPolling();
                } catch (error) {
                    runStatus.textContent = error.message;
                    startButton.disabled = false;
                }
            });
        }
        if (cancelButton) {
            cancelButton.addEventListener('click', async function () {
                try {
                    var data = await global.Companion.request(urls.understandingStatusUrl);
                    if (data.run) {
                        await global.Companion.request(urls.cancelUrl, global.Companion.jsonOptions('POST', { run_id: data.run.id }));
                    }
                    startUnderstandingPolling();
                } catch (error) {
                    runStatus.textContent = error.message;
                }
            });
        }
        startUnderstandingPolling();

        var assertionForm = document.getElementById('companion-assertion-form');
        var assertionList = document.getElementById('companion-assertion-list');
        var assertionStatus = document.getElementById('companion-assertion-status');
        var sourceNames = {
            chat: '聊天中的明确纠正', post_chat: '文章对话中的纠正', feedback: '你的纠正/确认',
            confirmed_memory: '你确认过的旧表述', manual: '你手动写下', question: '你的回答'
        };

        async function loadAssertions() {
            if (!assertionList) return;
            try {
                var data = await global.Companion.request(urls.assertionsUrl);
                assertionList.textContent = '';
                var activeItems = data.assertions.filter(function (item) { return item.status === 'active'; });
                if (!activeItems.length) {
                    assertionList.appendChild(h('p', 'companion-empty', '还没有正式断言。可以直接写一条，或在对话里纠正它。'));
                }
                activeItems.forEach(function (item) {
                    var card = h('div', 'companion-assertion-item');
                    var meta = h('div', 'companion-assertion-meta', (sourceNames[item.source] || item.source) + ' · 生效中');
                    var text = h('p', '', item.content || '你否定的旧说法（旧原文仅在权限允许时作排除依据）');
                    card.appendChild(meta);
                    card.appendChild(text);
                    if (item.suppressed_content && item.content) {
                        card.appendChild(h('small', 'companion-assertion-suppressed', '针对的旧说法：' + item.suppressed_content.slice(0, 140)));
                    }
                    var button = h('button', 'btn btn-sm', '撤销');
                    button.type = 'button';
                    button.addEventListener('click', async function () {
                        button.disabled = true;
                        try {
                            await global.Companion.request(
                                urls.assertionsUrl + '/' + item.id,
                                global.Companion.jsonOptions('PATCH', { status: 'superseded' }));
                            await loadAssertions();
                            profileRoot.companionProfile.refresh();
                        } catch (error) {
                            global.Companion.toast(error.message, 'error');
                            button.disabled = false;
                        }
                    });
                    card.appendChild(button);
                    assertionList.appendChild(card);
                });
            } catch (error) {
                assertionList.textContent = '';
                assertionList.appendChild(h('p', 'companion-empty', error.message));
            }
        }

        if (assertionForm) {
            assertionForm.addEventListener('submit', async function (event) {
                event.preventDefault();
                var button = assertionForm.querySelector('button[type="submit"]');
                button.disabled = true;
                assertionStatus.textContent = '正在保存…';
                try {
                    await global.Companion.request(urls.assertionsUrl, global.Companion.jsonOptions('POST', {
                        content: assertionForm.elements.content.value,
                        kind: assertionForm.elements.kind.value
                    }));
                    assertionForm.elements.content.value = '';
                    assertionStatus.textContent = '已作为最高优先级依据保存。';
                    await loadAssertions();
                    profileRoot.companionProfile.refresh();
                } catch (error) {
                    assertionStatus.textContent = error.message;
                } finally {
                    button.disabled = false;
                }
            });
        }
        loadAssertions();

        var ruleForm = document.getElementById('companion-rule-form');
        var ruleStatus = document.getElementById('companion-rule-status');
        var rulesActiveEl = document.getElementById('companion-rules-active');
        var rulesProposedEl = document.getElementById('companion-rules-proposed');
        var misreadsEl = document.getElementById('companion-misreads-list');

        function buildRuleItem(item) {
            var row = h('div', 'companion-rule-admin-item');
            var body = h('div');
            body.appendChild(h('p', '', item.rule));
            var metaParts = [];
            if (item.condition) metaParts.push('适用：' + item.condition);
            metaParts.push(item.source_type === 'inferred' ? 'AI 从纠正里推测' : '你明确要求');
            if (item.evidence_text && item.evidence_text !== item.rule) metaParts.push('依据：' + item.evidence_text.slice(0, 60));
            body.appendChild(h('small', '', metaParts.join(' · ')));
            row.appendChild(body);
            var actions = h('div', 'companion-rule-actions');
            if (item.status === 'proposed') {
                var approve = h('button', 'btn btn-sm btn-primary', '确认生效');
                approve.type = 'button';
                approve.addEventListener('click', async function () {
                    approve.disabled = true;
                    try {
                        await global.Companion.request(urls.rulesUrl + '/' + item.id,
                            global.Companion.jsonOptions('PATCH', { status: 'active' }));
                        loadRules();
                    } catch (error) {
                        global.Companion.toast(error.message, 'error');
                        approve.disabled = false;
                    }
                });
                actions.appendChild(approve);
            }
            var revoke = h('button', 'btn btn-sm', item.status === 'proposed' ? '忽略' : '撤销');
            revoke.type = 'button';
            revoke.addEventListener('click', async function () {
                revoke.disabled = true;
                try {
                    await global.Companion.request(urls.rulesUrl + '/' + item.id,
                        global.Companion.jsonOptions('PATCH', { status: 'superseded' }));
                    loadRules();
                } catch (error) {
                    global.Companion.toast(error.message, 'error');
                    revoke.disabled = false;
                }
            });
            actions.appendChild(revoke);
            row.appendChild(actions);
            return row;
        }

        async function loadRules() {
            if (!rulesActiveEl || !rulesProposedEl) return;
            try {
                var data = await global.Companion.request(urls.rulesUrl);
                var active = data.rules.filter(function (item) { return item.status === 'active'; });
                var proposed = data.rules.filter(function (item) { return item.status === 'proposed'; });
                rulesActiveEl.textContent = '';
                rulesProposedEl.textContent = '';
                if (!active.length) rulesActiveEl.appendChild(h('p', 'companion-empty', '还没有生效中的相处规则。'));
                active.forEach(function (item) { rulesActiveEl.appendChild(buildRuleItem(item)); });
                if (!proposed.length) rulesProposedEl.appendChild(h('p', 'companion-empty', '目前没有待确认的候选规则。'));
                proposed.forEach(function (item) { rulesProposedEl.appendChild(buildRuleItem(item)); });
            } catch (error) {
                rulesActiveEl.textContent = '';
                rulesActiveEl.appendChild(h('p', 'companion-empty', error.message));
            }
        }

        if (ruleForm) {
            ruleForm.addEventListener('submit', async function (event) {
                event.preventDefault();
                var button = ruleForm.querySelector('button[type="submit"]');
                button.disabled = true;
                ruleStatus.textContent = '正在保存…';
                try {
                    await global.Companion.request(urls.rulesUrl, global.Companion.jsonOptions('POST', {
                        rule: ruleForm.elements.rule.value,
                        condition: ruleForm.elements.condition.value
                    }));
                    ruleForm.reset();
                    ruleStatus.textContent = '已保存并立即生效。';
                    loadRules();
                } catch (error) {
                    ruleStatus.textContent = error.message;
                } finally {
                    button.disabled = false;
                }
            });
            loadRules();
        }

        async function loadMisreads() {
            if (!misreadsEl) return;
            try {
                var data = await global.Companion.request(urls.misreadsUrl);
                misreadsEl.textContent = '';
                var active = data.misreads.filter(function (item) { return item.status === 'active'; });
                if (!active.length) {
                    misreadsEl.appendChild(h('p', 'companion-empty', '还没有误读笔记。当你纠正它或点“这句理解偏了”后，它会记下自己容易看错的地方。'));
                }
                active.forEach(function (item) {
                    var card = h('div', 'companion-misread-admin-item');
                    var body = h('div');
                    body.appendChild(h('strong', '', '它容易误读成：' + item.mistaken_frame));
                    card.appendChild(body);
                    var right = h('div', 'companion-misread-arrow');
                    right.appendChild(h('p', '', '你纠正为：“' + (item.user_correction_quote || item.corrected_frame) + '”'));
                    right.appendChild(h('small', '',
                        '正确理解：' + item.corrected_frame + ' · 已提醒自检 ' + (item.occurrences || 1) + ' 次'));
                    right.appendChild(buildMisreadArchiveButton(item));
                    card.appendChild(right);
                    misreadsEl.appendChild(card);
                });
            } catch (error) {
                misreadsEl.textContent = '';
                misreadsEl.appendChild(h('p', 'companion-empty', error.message));
            }
        }

        function buildMisreadArchiveButton(item) {
            var button = h('button', 'btn btn-sm', '停用这条');
            button.type = 'button';
            button.addEventListener('click', async function () {
                button.disabled = true;
                try {
                    await global.Companion.request(urls.misreadsUrl + '/' + item.id,
                        global.Companion.jsonOptions('PATCH', { status: 'archived' }));
                    loadMisreads();
                } catch (error) {
                    global.Companion.toast(error.message, 'error');
                    button.disabled = false;
                }
            });
            return button;
        }
        loadMisreads();

        document.querySelectorAll('[data-memory-status]').forEach(function (button) {
            button.addEventListener('click', async function () {
                var card = button.closest('[data-memory-id]');
                var memoryId = card.dataset.memoryId;
                var status = button.dataset.memoryStatus;
                card.querySelectorAll('button').forEach(function (item) { item.disabled = true; });
                try {
                    await global.Companion.request(urls.memoryUrl + '/' + memoryId,
                        global.Companion.jsonOptions('PATCH', { status: status }));
                    if (status === 'rejected') {
                        card.remove();
                        global.Companion.toast('已否定这条旧线索，并记入纠正依据');
                    } else {
                        card.className = 'companion-memory is-' + status;
                        card.querySelector('.companion-memory-status').textContent =
                            status === 'confirmed' ? '已确认' : '过去的理解';
                        global.Companion.toast(status === 'confirmed'
                            ? '已作为你确认过的表述加入新引擎'
                            : '已标记为过去的理解，并停止作为当前依据');
                    }
                    loadAssertions();
                    profileRoot.companionProfile.refresh();
                } catch (error) {
                    global.Companion.toast(error.message, 'error');
                } finally {
                    if (card.isConnected) {
                        card.querySelectorAll('button').forEach(function (item) { item.disabled = false; });
                    }
                }
            });
        });

        document.querySelectorAll('[data-memory-delete]').forEach(function (button) {
            button.addEventListener('click', async function () {
                if (!global.confirm('确定删除这条旧线索吗？原始记录不会被删除。')) return;
                var card = button.closest('[data-memory-id]');
                try {
                    await global.Companion.request(urls.memoryUrl + '/' + card.dataset.memoryId,
                        global.Companion.jsonOptions('DELETE'));
                    card.remove();
                    loadAssertions();
                    profileRoot.companionProfile.refresh();
                    global.Companion.toast('这条旧线索已删除');
                } catch (error) {
                    global.Companion.toast(error.message, 'error');
                }
            });
        });

        var reviewButton = document.getElementById('companion-review-generate');
        var reviewStatus = document.getElementById('companion-review-status');
        var reviewPollTimer = null;

        async function pollReview() {
            try {
                var data = await global.Companion.request(urls.reviewUrl);
                var review = data.review;
                if (!review || review.status === 'pending' || review.status === 'running') {
                    reviewStatus.textContent = '正在阅读本月记录并生成回顾…';
                    reviewPollTimer = global.setTimeout(pollReview, 1500);
                    return;
                }
                if (review.status === 'done') {
                    reviewStatus.textContent = '本月回顾已生成，正在刷新…';
                    global.setTimeout(function () { global.location.reload(); }, 400);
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
                if (reviewPollTimer) global.clearTimeout(reviewPollTimer);
                reviewButton.disabled = true;
                reviewStatus.textContent = '正在加入月度回顾任务…';
                try {
                    await global.Companion.request(urls.reviewGenerateUrl, global.Companion.jsonOptions('POST', {}));
                    await pollReview();
                } catch (error) {
                    reviewStatus.textContent = error.message;
                    reviewButton.disabled = false;
                }
            });
            var currentReview = document.getElementById('companion-current-review');
            if (currentReview && (currentReview.dataset.reviewStatus === 'pending' || currentReview.dataset.reviewStatus === 'running')) {
                reviewButton.disabled = true;
                pollReview();
            }
        }
    });
})(window);


(function (global) {
    'use strict';

    document.addEventListener('DOMContentLoaded', function () {
        var section = document.getElementById('agent-memories-section');
        if (!section || !global.Companion) return;
        var page = document.getElementById('companion-admin-page');
        var urls = (page && page.dataset) || {};
        var listUrl = urls.agentMemoriesUrl || '/api/companion/agent-memories';
        var h = global.Companion.element;
        var request = global.Companion.request;
        var jsonOptions = global.Companion.jsonOptions;

        var listEl = document.getElementById('agent-memory-list');
        var logsEl = document.getElementById('agent-memory-logs');
        var countEl = document.getElementById('agent-memory-count');
        var statusEl = document.getElementById('agent-memory-status');
        var form = document.getElementById('agent-memory-form');
        var filterEl = document.getElementById('agent-memory-filter');
        var searchEl = document.getElementById('agent-memory-search');
        var state = { memories: [], logs: [], superseded: [] };
        var coreEl = document.getElementById('agent-core-profile');
        var coreMetaEl = document.getElementById('agent-core-meta');
        var dreamBtn = document.getElementById('agent-memory-dream-btn');
        var historyEl = document.getElementById('agent-memory-history');

        var catLabels = {
            fact: '关于你', event: '近况与计划', preference: '喜好与雷点',
            relationship: '共同记忆', style: '相处经验'
        };
        var sourceLabels = {
            chat_auto: '对话自动', agent_tool: '它主动记的', feedback: '反馈学到',
            manual: '你手动加的', reflection: '后台反思', chat_explicit: '你口头要求', dream: '深度整理'
        };
        var actionLabels = {
            add: '新记住', update: '修改记忆', forget: '忘掉', archive: '归档',
            inner_note: '内心手记', supersede: '状态更新（留旧版）', reinforce: '再次确认强化',
            link: '关联记忆', dream_batch: '✨ 深度整理（整批）', rollback: '已撤销'
        };
        var actorLabels = { user: '你', agent: '它自己', reflector: '反思器', feedback: '反馈', dream: 'Dreaming 整理器' };

        function filteredMemories() {
            var cat = filterEl ? filterEl.value : '';
            var kw = (searchEl && searchEl.value || '').trim().toLowerCase();
            return state.memories.filter(function (m) {
                if (cat && m.category !== cat) return false;
                if (kw && m.content.toLowerCase().indexOf(kw) === -1) return false;
                return true;
            });
        }

        function renderList() {
            if (!listEl) return;
            listEl.textContent = '';
            var items = filteredMemories();
            if (countEl) {
                countEl.textContent = '当前显示 ' + items.length + ' 条（共 ' + state.memories.length + ' 条生效记忆，置顶与近期优先召回）';
            }
            if (!items.length) {
                listEl.appendChild(h('p', 'companion-empty', '还没有这类记忆。聊几轮之后它会自己攒出来，你也可以在上方手动写一条。'));
                return;
            }
            items.forEach(function (m) {
                var card = h('div', 'agent-mem-card' + (m.pinned ? ' is-pinned' : ''));
                var metaRow = h('div', 'agent-mem-meta');
                var badge = h('span', 'agent-mem-badge is-' + m.category, m.category_label || catLabels[m.category] || m.category);
                metaRow.appendChild(badge);
                if (m.pinned) metaRow.appendChild(h('span', 'agent-mem-pin-tag', '置顶'));
                metaRow.appendChild(h('span', 'agent-mem-source', (sourceLabels[m.source] || m.source || '') + ' · 被引用 ' + (m.hit_count || 0) + ' 次 · ' + String(m.updated_at || '').slice(0, 10)));

                var contentP = h('p', 'agent-mem-content', m.content);
                var editBox = h('div', 'agent-mem-edit-box');
                editBox.style.display = 'none';
                var textarea = document.createElement('textarea');
                textarea.rows = 2;
                textarea.maxLength = 300;
                textarea.value = m.content;
                editBox.appendChild(textarea);
                var saveEdit = h('button', 'btn btn-sm btn-primary', '保存');
                saveEdit.type = 'button';
                saveEdit.type = 'button';
                var cancelEdit = h('button', 'btn btn-sm', '取消');
                cancelEdit.type = 'button';
                cancelEdit.type = 'button';
                editBox.appendChild(saveEdit);
                editBox.appendChild(document.createTextNode(' '));
                editBox.appendChild(cancelEdit);

                var btnRow = h('div', 'agent-mem-actions');
                var pinBtn = h('button', 'btn btn-sm', m.pinned ? '取消置顶' : '置顶');
                pinBtn.type = 'button';
                pinBtn.type = 'button';
                var editBtn = h('button', 'btn btn-sm', '修改');
                editBtn.type = 'button';
                editBtn.type = 'button';
                var forgetBtn = h('button', 'btn btn-sm agent-mem-forget-btn', '让它忘掉');
                forgetBtn.type = 'button';
                forgetBtn.type = 'button';

                pinBtn.addEventListener('click', async function () {
                    pinBtn.disabled = true;
                    try {
                        await request(listUrl + '/' + m.id, jsonOptions('PATCH', { pinned: !m.pinned }));
                        await loadAll();
                    } catch (error) {
                        statusEl.textContent = error.message;
                    } finally {
                        pinBtn.disabled = false;
                    }
                });
                editBtn.addEventListener('click', function () {
                    var opening = editBox.style.display === 'none';
                    editBox.style.display = opening ? 'block' : 'none';
                    editBtn.textContent = opening ? '收起编辑' : '修改';
                    if (opening) textarea.focus();
                });
                cancelEdit.addEventListener('click', function () {
                    editBox.style.display = 'none';
                    textarea.value = m.content;
                    editBtn.textContent = '修改';
                });
                saveEdit.addEventListener('click', async function () {
                    saveEdit.disabled = true;
                    try {
                        await request(listUrl + '/' + m.id, jsonOptions('PATCH', { content: textarea.value }));
                        await loadAll();
                    } catch (error) {
                        statusEl.textContent = error.message;
                        saveEdit.disabled = false;
                    }
                });
                forgetBtn.addEventListener('click', async function () {
                    if (!global.confirm('确定让它忘掉这条吗？忘掉后会记入黑名单，后台反思不会再自动把它记回来。')) return;
                    forgetBtn.disabled = true;
                    try {
                        await request(listUrl + '/' + m.id, jsonOptions('DELETE', {}));
                        await loadAll();
                    } catch (error) {
                        statusEl.textContent = error.message;
                        forgetBtn.disabled = false;
                    }
                });

                btnRow.appendChild(pinBtn);
                btnRow.appendChild(editBtn);
                btnRow.appendChild(forgetBtn);
                card.appendChild(metaRow);
                card.appendChild(contentP);
                card.appendChild(editBox);
                card.appendChild(btnRow);
                listEl.appendChild(card);
            });
        }

        function renderLogs() {
            if (!logsEl) return;
            logsEl.textContent = '';
            if (!state.logs.length) {
                logsEl.appendChild(h('p', 'companion-empty', '还没有记忆操作日志。'));
                return;
            }
            var list = h('div', 'agent-mem-log-list');
            state.logs.forEach(function (log) {
                var isNote = log.action === 'inner_note';
                var row = h('div', 'agent-mem-log-row' + (isNote ? ' is-inner-note' : ''));
                var head = h('div', 'agent-mem-log-meta');
                var label = isNote
                    ? '💭 内心手记（' + (catLabels[log.category] || '给自己留的话') + '）'
                    : (actionLabels[log.action] || log.action) + ' · ' + (actorLabels[log.actor] || log.actor);
                head.appendChild(h('strong', '', label));
                head.appendChild(h('time', '', ' ' + String(log.created_at || '').slice(0, 19)));
                row.appendChild(head);
                row.appendChild(h('p', 'agent-mem-log-content', log.content));
                if (log.reason && !isNote) {
                    row.appendChild(h('small', 'agent-mem-log-reason', '原因：' + log.reason));
                }
                if (log.has_snapshot && log.action !== 'rollback' && !isNote) {
                    var undoBtn = h('button', 'btn btn-sm agent-mem-undo-btn', log.action === 'dream_batch' ? '撤销整批整理' : '撤销这次改动');
                    undoBtn.type = 'button';
                    undoBtn.addEventListener('click', async function () {
                        if (!global.confirm('确定撤销这次记忆改动吗？会恢复改动前的内容、状态和整体印象。')) return;
                        undoBtn.disabled = true;
                        try {
                            await request(listUrl + '/logs/' + log.id + '/rollback', jsonOptions('POST', {}));
                            global.Companion.toast('已撤销这次记忆改动');
                            await loadAll();
                        } catch (error) {
                            statusEl.textContent = error.message;
                            undoBtn.disabled = false;
                        }
                    });
                    row.appendChild(undoBtn);
                }
                list.appendChild(row);
            });
            logsEl.appendChild(list);
        }

        function renderCore(data) {
            if (coreEl) {
                coreEl.textContent = data.core_profile || '还没有沉淀出整体印象。聊一段时间或点右上角“立即深度整理”，它会跨会话总结一份对你的稳定认识。';
            }
            if (coreMetaEl) {
                coreMetaEl.textContent = data.last_dream_at
                    ? ('上次深度整理：' + String(data.last_dream_at).slice(0, 19) + '。每次整理都留有快照，可在下方日志撤销。')
                    : '会自动合并重复碎片、更新过时状态、补充记忆关联。每次整理都有完整快照，误改可一键撤销。';
            }
        }

        function renderHistory() {
            if (!historyEl) return;
            historyEl.textContent = '';
            if (!state.superseded.length) {
                historyEl.appendChild(h('p', 'companion-empty', '暂无被取代的历史记忆。'));
                return;
            }
            state.superseded.forEach(function (m) {
                var item = h('div', 'agent-mem-history-item');
                item.appendChild(h('p', 'agent-mem-content', m.content));
                item.appendChild(h('small', 'agent-mem-source', '记录于 ' + String(m.created_at || '').slice(0, 10) + ' · 已被后续新情况更新（新 ID #' + (m.superseded_by || '?') + '）'));
                historyEl.appendChild(item);
            });
        }

        if (dreamBtn) {
            dreamBtn.addEventListener('click', async function () {
                dreamBtn.disabled = true;
                var original = dreamBtn.textContent;
                dreamBtn.textContent = '正在深度整理…';
                if (coreMetaEl) coreMetaEl.textContent = '正在通读现有记忆，合并碎片、梳理关系并更新整体印象（约十几秒）…';
                try {
                    var res = await request(listUrl + '/dream', jsonOptions('POST', {}, 120000));
                    if (res.skipped) {
                        global.Companion.toast(res.reason || '本次无需整理');
                    } else {
                        global.Companion.toast(res.summary || '记忆整理完成');
                    }
                    await loadAll();
                } catch (error) {
                    global.Companion.toast(error.message || '整理失败，请稍后重试');
                } finally {
                    dreamBtn.disabled = false;
                    dreamBtn.textContent = original;
                }
            });
        }

        async function loadAll() {
            try {
                var data = await request(listUrl);
                state.memories = data.memories || [];
                state.logs = data.logs || [];
                state.superseded = data.superseded || [];
                renderCore(data);
                renderList();
                renderLogs();
                renderHistory();
            } catch (error) {
                if (listEl) {
                    listEl.textContent = '';
                    listEl.appendChild(h('p', 'companion-empty', '读取失败：' + error.message + '（如果刚部署代码，请先运行 python -m backend.migrations）'));
                }
            }
        }

        if (filterEl) filterEl.addEventListener('change', renderList);
        if (searchEl) searchEl.addEventListener('input', renderList);
        if (form) {
            form.addEventListener('submit', async function (event) {
                event.preventDefault();
                var btn = form.querySelector('button[type="submit"]');
                btn.disabled = true;
                statusEl.textContent = '正在保存…';
                try {
                    await request(listUrl, jsonOptions('POST', {
                        content: form.elements.content.value,
                        category: form.elements.category.value,
                        pinned: form.elements.pinned.checked
                    }));
                    form.elements.content.value = '';
                    form.elements.pinned.checked = false;
                    statusEl.textContent = '已记住，立刻在所有聊天场景生效。';
                    await loadAll();
                } catch (error) {
                    statusEl.textContent = error.message;
                } finally {
                    btn.disabled = false;
                }
            });
        }
        loadAll();
    });
})(window);
