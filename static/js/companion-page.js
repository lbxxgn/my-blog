(function (global) {
    'use strict';

    document.addEventListener('DOMContentLoaded', function () {
        var studio = document.getElementById('companion-studio');
        if (!studio || !global.Companion) return;

        var displayName = studio.dataset.companionName || '伴侣';
        var h = global.Companion.element;
        var tabButtons = Array.from(studio.querySelectorAll('[data-studio-tab]'));
        var panels = Array.from(studio.querySelectorAll('[data-studio-panel]'));
        var decisionsUrl = studio.dataset.decisionsUrl;
        var createForm = document.getElementById('companion-decision-create');
        var listEl = document.getElementById('companion-decision-list');
        var globalStatus = document.getElementById('companion-decision-global-status');
        var newButton = document.getElementById('companion-new-decision');
        var cancelButton = document.getElementById('companion-cancel-decision');
        var dueBadge = studio.querySelector('[data-due-badge]');
        var profileRoot = studio.querySelector('[data-companion-profile]');
        var profileController = global.Companion.bindProfile(profileRoot);
        var decisionsLoaded = false;

        function activateTab(name, focusButton) {
            var valid = tabButtons.some(function (button) { return button.dataset.studioTab === name; });
            if (!valid) name = 'chat';
            tabButtons.forEach(function (button) {
                var active = button.dataset.studioTab === name;
                button.setAttribute('aria-selected', active ? 'true' : 'false');
                button.tabIndex = active ? 0 : -1;
                if (active && focusButton) button.focus();
            });
            panels.forEach(function (panel) {
                panel.hidden = panel.dataset.studioPanel !== name;
            });
            if (global.history && global.history.replaceState) {
                global.history.replaceState(null, '', global.location.pathname + global.location.search + (name === 'chat' ? '' : '#' + name));
            }
            if (name === 'profile') {
                if (profileController) profileController.refresh();
                loadHypotheses(false);
            }
            if (name === 'decisions') loadDecisions(false);
            if (name === 'chat') loadLivingContext();
        }

        tabButtons.forEach(function (button, index) {
            button.addEventListener('click', function () {
                activateTab(button.dataset.studioTab, false);
            });
            button.addEventListener('keydown', function (event) {
                if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
                event.preventDefault();
                var offset = event.key === 'ArrowRight' ? 1 : -1;
                var next = tabButtons[(index + offset + tabButtons.length) % tabButtons.length];
                activateTab(next.dataset.studioTab, true);
            });
        });

        function defaultReviewDate() {
            var date = new Date();
            date.setDate(date.getDate() + 14);
            var year = date.getFullYear();
            var month = String(date.getMonth() + 1).padStart(2, '0');
            var day = String(date.getDate()).padStart(2, '0');
            return year + '-' + month + '-' + day;
        }

        function openCreate(prefill) {
            prefill = prefill || {};
            createForm.hidden = false;
            createForm.elements.title.value = prefill.title || '';
            createForm.elements.situation.value = prefill.situation || '';
            createForm.elements.options.value = prefill.options || '';
            createForm.elements.expected_outcome.value = prefill.expected_outcome || '';
            createForm.elements.risks.value = prefill.risks || '';
            createForm.elements.review_at.value = prefill.review_at || defaultReviewDate();
            if (createForm.elements.falsifier_signal) {
                createForm.elements.falsifier_signal.value = prefill.falsifier_signal || '';
            }
            activateTab('decisions', false);
            createForm.scrollIntoView({ behavior: 'smooth', block: 'start' });
            (prefill.situation ? createForm.elements.options : createForm.elements.situation).focus();
        }

        newButton.addEventListener('click', function () { openCreate({}); });
        cancelButton.addEventListener('click', function () {
            createForm.hidden = true;
            globalStatus.textContent = '';
        });

        createForm.addEventListener('submit', async function (event) {
            event.preventDefault();
            var submitButton = document.getElementById('companion-submit-decision');
            submitButton.disabled = true;
            globalStatus.textContent = displayName + '正在结合你的画像、历史记录和过去的选择来分析…';
            try {
                var payload = {
                    title: createForm.elements.title.value,
                    situation: createForm.elements.situation.value,
                    options: createForm.elements.options.value,
                    expected_outcome: createForm.elements.expected_outcome.value,
                    risks: createForm.elements.risks.value,
                    review_at: createForm.elements.review_at.value,
                    falsifier_signal: createForm.elements.falsifier_signal ? createForm.elements.falsifier_signal.value : ''
                };
                globalStatus.textContent = displayName + '正在用“熟悉你的证据视角”和“不带过去印象的盲评视角”分别分析…';
                var data = await global.Companion.request(decisionsUrl, global.Companion.jsonOptions('POST', payload, 0));
                createForm.reset();
                createForm.hidden = true;
                globalStatus.textContent = '决策卡已经整理好。最后怎么选，由你来定。';
                await loadDecisions(true);
                var newCard = listEl.querySelector('[data-decision-id="' + data.decision.id + '"]');
                if (newCard) newCard.scrollIntoView({ behavior: 'smooth', block: 'start' });
            } catch (error) {
                globalStatus.textContent = error.message;
            } finally {
                submitButton.disabled = false;
            }
        });

        studio.addEventListener('companion:make-decision', function (event) {
            var detail = event.detail || {};
            var situation = detail.situation || '';
            if (detail.postId && studio.dataset.selectedPostTitle) {
                situation = '关于记录《' + studio.dataset.selectedPostTitle + '》：\n' + situation;
            }
            openCreate({ title: detail.title || '', situation: situation });
            globalStatus.textContent = '我把你们刚才聊到的内容带过来了，确认一下情境和选项再开始分析。';
        });

        function appendListSection(parent, title, items, className) {
            if (!items || !items.length) return;
            var section = h('div', 'decision-analysis-section ' + (className || ''));
            section.appendChild(h('h5', '', title));
            var list = h('ul');
            items.forEach(function (item) { list.appendChild(h('li', '', item)); });
            section.appendChild(list);
            parent.appendChild(section);
        }

        function buildAnalysis(decision) {
            var analysis = decision.analysis || {};
            var box = h('div', 'decision-analysis-body');
            var core = h('div', 'decision-core-question');
            core.appendChild(h('span', 'decision-eyebrow', '真正要决定什么'));
            core.appendChild(h('p', 'decision-core-main', analysis.core_question || decision.situation));
            if (analysis.underlying_question) {
                core.appendChild(h('p', 'decision-core-sub', analysis.underlying_question));
            }
            box.appendChild(core);

            var blind = decision.blind_analysis || {};
            if (blind.summary || (blind.key_tradeoffs && blind.key_tradeoffs.length)) {
                var blindBox = h('div', 'companion-decision-blind');
                blindBox.appendChild(h('strong', '', '不带过去印象的盲评视角（只看这次处境与选项）'));
                if (blind.core_question) blindBox.appendChild(h('p', '', '核心权衡：' + blind.core_question));
                if (blind.summary) blindBox.appendChild(h('p', '', blind.summary));
                appendListSection(blindBox, '关键取舍', blind.key_tradeoffs || [], 'is-satisfies');
                appendListSection(blindBox, '最容易误判的地方', blind.watch_out_for || [], 'is-unknowns');
                box.appendChild(blindBox);
            }
            if (decision.perspective_diff) {
                var diffBox = h('div', 'companion-decision-diff');
                diffBox.appendChild(h('strong', '', '两种视角的分歧与互补'));
                diffBox.appendChild(h('p', '', decision.perspective_diff));
                box.appendChild(diffBox);
            }

            if (analysis.criteria && analysis.criteria.length) {
                var criteriaSection = h('div', 'decision-analysis-section');
                criteriaSection.appendChild(h('h4', '', '你真正看重的条件'));
                var criteriaList = h('div', 'decision-criteria-list');
                var sourceMap = {};
                (decision.sources || []).forEach(function (source) { sourceMap[source.id] = source; });
                analysis.criteria.forEach(function (criterion) {
                    var item = h('div', 'decision-criterion');
                    item.appendChild(h('strong', '', criterion.name));
                    item.appendChild(h('p', '', criterion.reason));
                    var cited = (criterion.source_ids || []).map(function (id) { return sourceMap[id]; }).filter(Boolean);
                    if (cited.length) {
                        var links = h('div', 'decision-criterion-links');
                        cited.forEach(function (source) {
                            var link = h('a', '', '依据：《' + (source.title || '未命名记录') + '》');
                            link.href = source.url;
                            links.appendChild(link);
                        });
                        item.appendChild(links);
                    }
                    criteriaList.appendChild(item);
                });
                criteriaSection.appendChild(criteriaList);
                box.appendChild(criteriaSection);
            }

            if (analysis.options && analysis.options.length) {
                var optionsSection = h('div', 'decision-analysis-section');
                optionsSection.appendChild(h('h4', '', '每个选项在满足什么、牺牲什么'));
                var grid = h('div', 'decision-options-grid');
                analysis.options.forEach(function (option) {
                    var card = h('div', 'decision-option');
                    card.appendChild(h('h5', '', option.name));
                    appendListSection(card, '满足的在意', option.satisfies, 'is-satisfies');
                    appendListSection(card, '可能的牺牲', option.sacrifices, 'is-sacrifices');
                    appendListSection(card, '还看不清的', option.unknowns, 'is-unknowns');
                    grid.appendChild(card);
                });
                optionsSection.appendChild(grid);
                box.appendChild(optionsSection);
            }

            appendListSection(box, '目前还缺的事实（担心不等于事实）', analysis.missing_facts, 'decision-missing-facts');
            if (analysis.smallest_test) {
                var test = h('div', 'decision-highlight is-test');
                test.appendChild(h('strong', '', '最小成本验证'));
                test.appendChild(h('p', '', analysis.smallest_test));
                box.appendChild(test);
            }
            if (analysis.reflection_question) {
                var question = h('div', 'decision-highlight is-question');
                question.appendChild(h('strong', '', '留给你的一个问题'));
                question.appendChild(h('p', '', analysis.reflection_question));
                box.appendChild(question);
            }
            return box;
        }

        function fieldLabel(text, input) {
            var label = h('label', 'companion-field');
            label.appendChild(h('span', '', text));
            label.appendChild(input);
            return label;
        }

        function textInput(name, value, placeholder, multiline) {
            var input = document.createElement(multiline ? 'textarea' : 'input');
            input.name = name;
            input.value = value || '';
            input.placeholder = placeholder || '';
            if (multiline) input.rows = 2;
            else input.type = name === 'review_at' ? 'date' : 'text';
            return input;
        }

        function buildDecisionCard(decision) {
            var card = h('article', 'companion-decision-card is-' + decision.status);
            card.dataset.decisionId = decision.id;

            var top = h('div', 'decision-card-top');
            var badgeClass = 'decision-status-badge';
            var badgeText = '思考中';
            if (decision.status === 'decided') {
                badgeText = decision.due ? '该回看了' : '已做选择';
                if (decision.due) badgeClass += ' is-due';
            } else if (decision.status === 'reviewed') {
                badgeText = '已回看';
                badgeClass += ' is-reviewed';
            }
            top.appendChild(h('span', badgeClass, badgeText));

            var topActions = h('div', 'decision-card-actions');
            if (decision.review_at) topActions.appendChild(h('span', 'decision-review-date', '回看：' + decision.review_at));
            var deleteButton = h('button', 'decision-delete-button', '删除');
            deleteButton.type = 'button';
            deleteButton.addEventListener('click', async function () {
                if (!global.confirm('确定删除这张决策卡和它的回看记录吗？原始日常文章不会受影响。')) return;
                deleteButton.disabled = true;
                try {
                    await global.Companion.request(decisionsUrl + '/' + decision.id, global.Companion.jsonOptions('DELETE'));
                    globalStatus.textContent = '这张决策卡已删除。';
                    await loadDecisions(true);
                } catch (error) {
                    globalStatus.textContent = error.message;
                    deleteButton.disabled = false;
                }
            });
            topActions.appendChild(deleteButton);
            top.appendChild(topActions);
            card.appendChild(top);
            card.appendChild(h('h3', 'decision-card-title', decision.title));

            var situation = h('div', 'decision-situation');
            situation.appendChild(h('span', 'decision-eyebrow', '当时的情境'));
            situation.appendChild(h('p', '', decision.situation));
            card.appendChild(situation);

            var analysisDetails = h('details', 'decision-details decision-analysis-details');
            analysisDetails.open = decision.status === 'exploring' && !decision.final_choice;
            analysisDetails.appendChild(h('summary', '', displayName + '看到的取舍、未知与验证方向'));
            analysisDetails.appendChild(buildAnalysis(decision));
            card.appendChild(analysisDetails);

            var choiceDetails = h('details', 'decision-details decision-choice-details');
            choiceDetails.appendChild(h('summary', '', decision.final_choice
                ? '我的选择：' + decision.final_choice
                : '想清楚后，记录我的选择与理由'));
            var choiceForm = h('form', 'decision-inline-form');
            var choiceGrid = h('div', 'companion-form-grid');
            var choiceInput = textInput('final_choice', decision.final_choice, '可以写选项名，也可以写你真正想做的组合');
            var reviewInput = textInput('review_at', decision.review_at);
            choiceGrid.appendChild(fieldLabel('最终选择（由你填写）', choiceInput));
            choiceGrid.appendChild(fieldLabel('回看日期', reviewInput));
            choiceGrid.appendChild(fieldLabel('为什么这么选', textInput('choice_reason', decision.choice_reason, '那一刻真正说服你的理由…', true)));
            choiceGrid.appendChild(fieldLabel('你期待会发生什么', textInput('expected_outcome', decision.expected_outcome, '之后对照现实时，这里会很重要…', true)));
            choiceGrid.appendChild(fieldLabel('仍然担心什么', textInput('risks', decision.risks, '把担心留下来，回看时才知道准不准…', true)));
            choiceGrid.appendChild(fieldLabel('证伪信号（出现什么事实就要重新审视判断）',
                textInput('falsifier_signal', decision.falsifier_signal || (decision.analysis && decision.analysis.falsifier_signal) || '', '具体可观察的现实信号…', true)));
            var confidenceInput = textInput('prediction_confidence', String(decision.prediction_confidence != null ? decision.prediction_confidence : 50), '');
            confidenceInput.type = 'number';
            confidenceInput.min = '0';
            confidenceInput.max = '100';
            choiceGrid.appendChild(fieldLabel('当前把握度（0～100%）', confidenceInput));
            choiceForm.appendChild(choiceGrid);
            var choiceActions = h('div', 'companion-form-actions');
            var choiceSubmit = h('button', 'btn btn-sm btn-primary', '保存我的选择');
            choiceSubmit.type = 'submit';
            choiceActions.appendChild(choiceSubmit);
            choiceForm.appendChild(choiceActions);
            choiceForm.addEventListener('submit', async function (event) {
                event.preventDefault();
                choiceSubmit.disabled = true;
                try {
                    var payload = {
                        final_choice: choiceInput.value,
                        review_at: reviewInput.value,
                        choice_reason: choiceForm.elements.choice_reason.value,
                        expected_outcome: choiceForm.elements.expected_outcome.value,
                        risks: choiceForm.elements.risks.value,
                        falsifier_signal: choiceForm.elements.falsifier_signal.value,
                        prediction_confidence: Number(choiceForm.elements.prediction_confidence.value || 50)
                    };
                    var data = await global.Companion.request(
                        decisionsUrl + '/' + decision.id, global.Companion.jsonOptions('PATCH', payload));
                    card.replaceWith(buildDecisionCard(data.decision));
                    globalStatus.textContent = payload.final_choice
                        ? '已记下你的选择，并作为里程碑放进我们的对话主线。等现实给出回应后一起回看。'
                        : '选择记录已更新。';
                } catch (error) {
                    globalStatus.textContent = error.message;
                    choiceSubmit.disabled = false;
                }
            });
            choiceDetails.appendChild(choiceForm);
            card.appendChild(choiceDetails);

            if (decision.outcome) {
                var outcomeBox = h('div', 'decision-outcome-box');
                outcomeBox.appendChild(h('span', 'decision-eyebrow', '后来实际发生的事'));
                outcomeBox.appendChild(h('p', 'decision-outcome-text', decision.outcome));
                card.appendChild(outcomeBox);
            }
            if (decision.outcome_html) {
                var reflection = h('div', 'decision-reflection');
                reflection.appendChild(h('h4', '', '一起回看'));
                var reflectionContent = h('div', 'decision-reflection-content');
                reflectionContent.innerHTML = decision.outcome_html;
                reflection.appendChild(reflectionContent);
                card.appendChild(reflection);
            }
            if (decision.outcome_insight) {
                var insight = h('div', 'decision-highlight is-insight');
                insight.appendChild(h('strong', '', '这会如何修正我对你的理解'));
                insight.appendChild(h('p', '', decision.outcome_insight));
                card.appendChild(insight);
            }
            if (decision.review_error) {
                card.appendChild(h('p', 'decision-error-note', 'AI 回看暂时未完成：' + decision.review_error));
            }

            var reviewDetails = h('details', 'decision-details decision-review-details');
            reviewDetails.open = Boolean(decision.due || decision.review_error);
            reviewDetails.appendChild(h('summary', '', decision.due
                ? '回来看看：现实后来怎样了？'
                : decision.outcome ? '补充结果或重新回看' : '事情后来怎么样了？'));
            var reviewForm = h('form', 'decision-inline-form');
            var outcomeInput = textInput('outcome', decision.outcome, '不用评价对错，只写后来真实发生了什么、你有什么新发现…', true);
            outcomeInput.rows = 4;
            outcomeInput.required = true;
            reviewForm.appendChild(fieldLabel('实际结果', outcomeInput));
            var reviewActions = h('div', 'companion-form-actions');
            var reviewSubmit = h('button', 'btn btn-sm btn-primary', decision.review_error ? '重试 AI 回看'
                : decision.outcome && decision.outcome_html ? '重新整理这次回看' : '保存结果并一起回看');
            reviewSubmit.type = 'submit';
            reviewActions.appendChild(reviewSubmit);
            reviewActions.appendChild(h('span', 'companion-status', '你写的结果会先保存，不会因为 AI 失败而丢失。'));
            reviewForm.appendChild(reviewActions);
            reviewForm.addEventListener('submit', async function (event) {
                event.preventDefault();
                reviewSubmit.disabled = true;
                globalStatus.textContent = '先保存你写下的结果，再对照当时的期待与担忧慢慢回看…';
                try {
                    var data = await global.Companion.request(
                        decisionsUrl + '/' + decision.id + '/review',
                        global.Companion.jsonOptions('POST', { outcome: outcomeInput.value }, 0));
                    card.replaceWith(buildDecisionCard(data.decision));
                    globalStatus.textContent = '回看完成了。它也会进入之后的对话和画像，帮我更准确地理解你。';
                    profileController.refresh();
                } catch (error) {
                    globalStatus.textContent = error.message;
                    if (error.data && error.data.decision) {
                        card.replaceWith(buildDecisionCard(error.data.decision));
                    } else {
                        reviewSubmit.disabled = false;
                    }
                }
            });
            reviewDetails.appendChild(reviewForm);
            card.appendChild(reviewDetails);

            if (decision.sources && decision.sources.length) {
                var sources = h('details', 'decision-sources');
                sources.appendChild(h('summary', '', '这张卡引用的记录（' + decision.sources.length + '）'));
                var links = h('div', 'companion-source-links');
                decision.sources.forEach(function (source) {
                    var link = h('a', '', source.title || '未命名记录');
                    link.href = source.url;
                    links.appendChild(link);
                });
                sources.appendChild(links);
                card.appendChild(sources);
            }
            return card;
        }

        async function loadDecisions(force) {
            if (decisionsLoaded && !force) return;
            decisionsLoaded = true;
            try {
                var data = await global.Companion.request(decisionsUrl);
                listEl.textContent = '';
                if (dueBadge) {
                    dueBadge.textContent = String(data.due_count || 0);
                    dueBadge.hidden = !data.due_count;
                }
                if (!data.decisions.length) {
                    var empty = h('div', 'companion-decision-empty');
                    empty.appendChild(h('h3', '', '还没有决策卡'));
                    empty.appendChild(h('p', '', '当你面对一个不想草率回答的选择，可以在这里慢慢拆开，也可以先在“对话”里切换“陪我理解决策”聊几句。'));
                    var button = h('button', 'btn btn-primary', '创建第一张决策卡');
                    button.type = 'button';
                    button.addEventListener('click', function () { openCreate({}); });
                    empty.appendChild(button);
                    listEl.appendChild(empty);
                    return;
                }
                data.decisions.forEach(function (decision) {
                    listEl.appendChild(buildDecisionCard(decision));
                });
            } catch (error) {
                decisionsLoaded = false;
                listEl.textContent = '';
                listEl.appendChild(h('p', 'companion-empty', error.message));
            }
        }

        var hypothesesSection = document.getElementById('companion-hypotheses-section');
        var hypothesesList = document.getElementById('companion-hypothesis-list');
        var hypothesisFilter = document.getElementById('companion-hypothesis-filter');
        var activeQuestionBox = document.getElementById('companion-active-question');

        function horizonLabel(value) {
            return { long_term: '长期尺度', stage: '阶段尺度', current: '近期状态' }[value] || value;
        }

        function buildHypothesisCard(item) {
            var card = h('article', 'companion-hypothesis-card is-' + item.status);
            card.dataset.hypothesisId = item.id;
            var labels = {
                candidate: '待验证 · 暂不进入稳定画像',
                supported: '多证据支持',
                confirmed: '你确认过',
                contested: '存在争议 · 带条件看待',
            };
            var top = h('div', 'hypothesis-card-top');
            top.appendChild(h('span', 'hypothesis-status-badge', labels[item.status] || item.status));
            top.appendChild(h('span', 'hypothesis-meta-text', horizonLabel(item.horizon) + ' · 独立 ' + (item.independent_days || 0) + ' 天'));
            card.appendChild(top);
            var kindBadges = { loop: '处境回路', chapter: '正在展开的章节', pattern: '有条件倾向' };
            card.appendChild(h('span', 'hypothesis-meta-text', kindBadges[item.hypothesis_kind] || '有条件倾向'));
            card.appendChild(h('h4', '', item.statement));
            if (item.scope_condition) {
                card.appendChild(h('p', 'hypothesis-scope', '适用条件：' + item.scope_condition));
            }
            var loopLabels = {
                trigger: '触发', interpretation: '担心/解读', impulse_action: '行动',
                short_term_benefit: '短期保护', long_term_cost: '长期代价', protection_intent: '保护意图'
            };
            var loop = item.loop || {};
            var loopParts = Object.keys(loopLabels)
                .filter(function (key) { return loop[key]; })
                .map(function (key) { return loopLabels[key] + '：' + loop[key]; });
            if (loopParts.length) {
                card.appendChild(h('p', 'hypothesis-loop-summary', loopParts.join(' · ')));
            }
            card.appendChild(h('p', 'hypothesis-counts',
                '支持材料 ' + (item.support_count || 0) + ' 段 · 反例 ' + (item.counter_count || 0)
                + ' 段 · 独特结果（另一条路）' + (item.exception_count || 0) + ' 次'));

            var supports = (item.evidence || []).filter(function (ev) { return ev.polarity === 'support'; });
            var counters = (item.evidence || []).filter(function (ev) { return ev.polarity === 'counter'; });
            var exceptions = item.exception_evidence && item.exception_evidence.length
                ? item.exception_evidence
                : (item.evidence || []).filter(function (ev) { return ev.polarity === 'exception'; });
            if (supports.length || counters.length || exceptions.length) {
                var evidenceDetails = h('details', 'hypothesis-evidence-details');
                evidenceDetails.appendChild(h('summary', '', '看看支持、反例与独特结果'));
                [
                    ['support', '支持它的原文', supports],
                    ['counter', '反例 / 反驳证据', counters],
                    ['exception', '独特结果 / 另一条路的证据', exceptions]
                ].forEach(function (group) {
                    if (!group[2].length) return;
                    var block = h('div', 'hypothesis-evidence-group is-' + group[0]);
                    block.appendChild(h('strong', '', group[1]));
                    group[2].slice(0, 6).forEach(function (ev) {
                        var quote = h('blockquote', '', '“' + ev.quote + '”');
                        var link = h('a', '', (ev.post_title || '来源记录') + ' · ' + (ev.observed_at || ''));
                        link.href = ev.url;
                        quote.appendChild(link);
                        block.appendChild(quote);
                    });
                    evidenceDetails.appendChild(block);
                });
                card.appendChild(evidenceDetails);
            }

            var actions = h('div', 'hypothesis-card-actions');
            var accurateButton = h('button', 'btn btn-sm', '说得准');
            accurateButton.type = 'button';
            accurateButton.addEventListener('click', async function () {
                accurateButton.disabled = true;
                try {
                    await global.Companion.request(
                        hypothesesSection.dataset.hypothesesUrl + '/' + item.id,
                        global.Companion.jsonOptions('PATCH', { feedback: 'accurate' }));
                    global.Companion.toast('已记下你的确认');
                    await loadHypotheses(true);
                    profileController.refresh();
                } catch (error) {
                    global.Companion.toast(error.message, 'error');
                    accurateButton.disabled = false;
                }
            });
            actions.appendChild(accurateButton);

            var correctDetails = h('details', 'hypothesis-correct-details');
            correctDetails.appendChild(h('summary', 'btn btn-sm', '纠正它'));
            var form = h('form', 'hypothesis-correct-form');
            var reasonSelect = document.createElement('select');
            reasonSelect.name = 'feedback';
            reasonSelect.innerHTML = '<option value="overgeneralized">以偏概全，缺条件</option><option value="inaccurate">不符合我</option><option value="changed">以前对，现在变了</option><option value="not_me">把别人或引文当成我</option>';
            var correctionInput = document.createElement('textarea');
            correctionInput.name = 'correction';
            correctionInput.rows = 2;
            correctionInput.maxLength = 2000;
            correctionInput.placeholder = '用你的原话说说：到底是什么条件、什么地方不一样？';
            var submit = h('button', 'btn btn-sm btn-primary', '保存我的纠正');
            submit.type = 'submit';
            form.appendChild(reasonSelect);
            form.appendChild(correctionInput);
            form.appendChild(submit);
            form.addEventListener('submit', async function (event) {
                event.preventDefault();
                submit.disabled = true;
                try {
                    await global.Companion.request(
                        hypothesesSection.dataset.hypothesesUrl + '/' + item.id,
                        global.Companion.jsonOptions('PATCH', {
                            feedback: reasonSelect.value,
                            correction: correctionInput.value
                        }));
                    global.Companion.toast('已按你的原话更新约束，并安排重新收窄这条理解');
                    await loadHypotheses(true);
                    profileController.refresh();
                } catch (error) {
                    global.Companion.toast(error.message, 'error');
                    submit.disabled = false;
                }
            });
            correctDetails.appendChild(form);
            actions.appendChild(correctDetails);
            card.appendChild(actions);
            return card;
        }

        async function loadHypotheses(force) {
            if (!hypothesesSection || !hypothesesList) return;
            if (hypothesesSection.dataset.loaded === '1' && !force) return;
            try {
                var query = hypothesisFilter ? hypothesisFilter.value : 'supported,confirmed,contested';
                var data = await global.Companion.request(
                    hypothesesSection.dataset.hypothesesUrl + '?status=' + encodeURIComponent(query));
                hypothesesList.textContent = '';
                hypothesesSection.dataset.loaded = '1';
                if (!data.hypotheses.length) {
                    var empty = h('p', 'companion-empty', '还没有跨时间验证后的模式假设。先在后台回填近期记录，或直接告诉我你的明确偏好。');
                    hypothesesList.appendChild(empty);
                } else {
                    data.hypotheses.forEach(function (item) {
                        hypothesesList.appendChild(buildHypothesisCard(item));
                    });
                }
                renderActiveQuestion(data.hypotheses);
            } catch (error) {
                hypothesesList.textContent = '';
                hypothesesList.appendChild(h('p', 'companion-empty', error.message));
            }
        }

        function renderActiveQuestion(items) {
            if (!activeQuestionBox) return;
            var contested = (items || []).find(function (item) { return item.status === 'contested'; });
            activeQuestionBox.textContent = '';
            if (!contested || global.sessionStorage.getItem('companionSkipQuestion') === String(contested.id)) {
                activeQuestionBox.hidden = true;
                return;
            }
            activeQuestionBox.hidden = false;
            activeQuestionBox.appendChild(h('strong', '', '有个地方我还没拿准'));
            activeQuestionBox.appendChild(h('p', '',
                '关于「' + contested.statement + '」，不同记录里的你有些不一样。真正让结果不同的因素通常是什么？'));
            var buttons = h('div', 'companion-active-question-actions');
            var answerButton = h('button', 'btn btn-sm btn-primary', '去对话里告诉它');
            answerButton.type = 'button';
            answerButton.addEventListener('click', function () {
                activateTab('chat', false);
                var input = studio.querySelector('.companion-chat-surface [data-chat-input]');
                var mode = studio.querySelector('.companion-chat-surface select[data-chat-mode]');
                if (mode) mode.value = 'clarify';
                if (input) {
                    input.value = '其实我的情况是：关于「' + contested.statement.slice(0, 60) + '」，';
                    input.focus();
                    input.setSelectionRange(input.value.length, input.value.length);
                    input.dispatchEvent(new Event('input', { bubbles: true }));
                }
            });
            var skipButton = h('button', 'btn btn-sm', '暂不讨论');
            skipButton.type = 'button';
            skipButton.addEventListener('click', function () {
                global.sessionStorage.setItem('companionSkipQuestion', String(contested.id));
                activeQuestionBox.hidden = true;
            });
            buttons.appendChild(answerButton);
            buttons.appendChild(skipButton);
            activeQuestionBox.appendChild(buttons);
        }

        if (hypothesisFilter) {
            hypothesisFilter.addEventListener('change', function () { loadHypotheses(true); });
        }
        loadHypotheses(false);

        var livingNotesBox = studio.querySelector('[data-living-notes]');
        var livingThreadList = studio.querySelector('[data-thread-list]');
        var threadForm = studio.querySelector('[data-thread-form]');
        var threadInput = studio.querySelector('[data-thread-input]');
        var threadStatus = studio.querySelector('[data-thread-status]');
        var gotoProfileButton = studio.querySelector('[data-goto-profile]');
        var threadsUrl = studio.dataset.threadsUrl || '/api/companion/threads';

        if (global.window && global.window.innerWidth < 1120) {
            studio.querySelectorAll('.companion-living-card').forEach(function (card) {
                card.open = false;
            });
        }

        function fillPromptAndFocus(text) {
            var chatInput = studio.querySelector('.companion-chat-surface [data-chat-input]');
            activateTab('chat', false);
            if (!chatInput) return;
            chatInput.value = text;
            chatInput.dispatchEvent(new Event('input', { bubbles: true }));
            chatInput.focus();
            chatInput.setSelectionRange(chatInput.value.length, chatInput.value.length);
        }

        function buildThreadRow(thread) {
            var row = h('div', 'companion-living-thread-row');
            row.appendChild(h('p', '', (thread.status === 'active' ? '● ' : thread.status === 'paused' ? 'Ⅱ ' : '✓ ') + thread.question));
            var meta = h('div', 'companion-living-thread-meta');
            if (thread.status !== 'resolved') {
                var dateInput = document.createElement('input');
                dateInput.type = 'date';
                dateInput.value = thread.next_follow_up_at || '';
                dateInput.title = '约定续聊日期（留空则不约定）';
                dateInput.setAttribute('aria-label', '约定续聊日期');
                dateInput.addEventListener('change', async function () {
                    try {
                        await global.Companion.request(threadsUrl + '/' + thread.id,
                            global.Companion.jsonOptions('PATCH', { next_follow_up_at: dateInput.value }));
                        if (threadStatus) threadStatus.textContent = dateInput.value ? '已约定 ' + dateInput.value + ' 接着聊' : '已取消续聊约定';
                        loadLivingContext();
                    } catch (error) {
                        if (threadStatus) threadStatus.textContent = error.message;
                    }
                });
                meta.appendChild(dateInput);
                var toggleButton = h('button', 'btn btn-sm', thread.status === 'active' ? '放一放' : '重新推进');
                toggleButton.type = 'button';
                toggleButton.addEventListener('click', async function () {
                    toggleButton.disabled = true;
                    try {
                        await global.Companion.request(threadsUrl + '/' + thread.id,
                            global.Companion.jsonOptions('PATCH', { status: thread.status === 'active' ? 'paused' : 'active' }));
                        loadLivingContext();
                    } catch (error) {
                        if (threadStatus) threadStatus.textContent = error.message;
                        toggleButton.disabled = false;
                    }
                });
                meta.appendChild(toggleButton);
                var resolveButton = h('button', 'btn btn-sm', '有答案了');
                resolveButton.type = 'button';
                resolveButton.addEventListener('click', async function () {
                    resolveButton.disabled = true;
                    try {
                        await global.Companion.request(threadsUrl + '/' + thread.id,
                            global.Companion.jsonOptions('PATCH', { status: 'resolved' }));
                        loadLivingContext();
                    } catch (error) {
                        if (threadStatus) threadStatus.textContent = error.message;
                        resolveButton.disabled = false;
                    }
                });
                meta.appendChild(resolveButton);
            }
            row.appendChild(meta);
            return row;
        }

        async function loadLivingContext() {
            if (!livingNotesBox || !studio.dataset.livingContextUrl) return;
            try {
                var data = await global.Companion.request(studio.dataset.livingContextUrl);
                livingNotesBox.textContent = '';
                var notes = data.notes || [];
                if (!notes.length) {
                    livingNotesBox.appendChild(h('p', 'companion-status', '还没有正在悬着的理解。多聊几句或回填一些日常记录后，这里会慢慢长出便签。'));
                } else {
                    notes.forEach(function (note) {
                        var card = h('div', 'companion-living-note');
                        card.appendChild(h('span', 'companion-living-note-title', note.title));
                        card.appendChild(h('p', '', note.text));
                        var chatBtn = h('button', 'btn btn-sm', '接着聊这句');
                        chatBtn.type = 'button';
                        chatBtn.addEventListener('click', function () { fillPromptAndFocus(note.prompt); });
                        card.appendChild(chatBtn);
                        livingNotesBox.appendChild(card);
                    });
                }
                if (livingThreadList) {
                    livingThreadList.textContent = '';
                    var threads = (data.threads || []).filter(function (item) { return item.status !== 'resolved'; });
                    if (!threads.length) {
                        livingThreadList.appendChild(h('p', 'companion-status', '还没有长期问题。'));
                    }
                    threads.forEach(function (thread) { livingThreadList.appendChild(buildThreadRow(thread)); });
                }
            } catch (error) {
                livingNotesBox.textContent = '';
                livingNotesBox.appendChild(h('p', 'companion-status', error.message));
            }
        }

        if (threadForm) {
            threadForm.addEventListener('submit', async function (event) {
                event.preventDefault();
                var question = threadInput ? threadInput.value.trim() : '';
                if (!question) return;
                if (threadStatus) threadStatus.textContent = '正在放上…';
                try {
                    await global.Companion.request(threadsUrl, global.Companion.jsonOptions('POST', { question: question }));
                    threadInput.value = '';
                    if (threadStatus) threadStatus.textContent = '已放进长期问题（最多同时推进 3 个）';
                    loadLivingContext();
                } catch (error) {
                    if (threadStatus) threadStatus.textContent = error.message;
                }
            });
        }
        if (gotoProfileButton) {
            gotoProfileButton.addEventListener('click', function () { activateTab('profile', false); });
        }
        loadLivingContext();

        var initialTab = global.location.hash === '#decisions' ? 'decisions'
            : global.location.hash === '#profile' && !studio.dataset.selectedPostId ? 'profile' : 'chat';
        activateTab(initialTab, false);
        loadDecisions(false);
    });
})(window);
