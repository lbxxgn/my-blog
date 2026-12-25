(function (global) {
    'use strict';

    document.addEventListener('DOMContentLoaded', function () {
        var page = document.getElementById('companion-admin-page');
        if (!page || !global.Companion) return;
        var urls = page.dataset;
        var h = global.Companion.element;
        var profileRoot = page.querySelector('[data-companion-profile]');
        global.Companion.bindProfile(profileRoot);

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
                            ? settingsForm.elements.chat_model.value : ''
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
