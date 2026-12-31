(function (global) {
    'use strict';

    function ready(fn) {
        if (global.document.readyState === 'loading') {
            global.document.addEventListener('DOMContentLoaded', fn);
        } else {
            fn();
        }
    }

    function pad2(n) { return n < 10 ? '0' + n : '' + n; }
    function localDateStr(d) { return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()); }
    function shiftLocalDate(dateStr, deltaDays) {
        var parts = String(dateStr || '').split('-').map(Number);
        if (parts.length !== 3 || !parts[0]) return dateStr;
        return localDateStr(new Date(parts[0], parts[1] - 1, parts[2] + deltaDays));
    }

    ready(function () {
        var root = document.getElementById('agent-app');
        if (!root || !root.dataset.overviewUrl) return;

        var urls = root.dataset;
        var csrfToken = (document.querySelector('meta[name="csrf_token"]') || {}).content || '';
        var serverToday = urls.today;

        function toast(msg, type) {
            if (global.SB && typeof global.SB.showToast === 'function') global.SB.showToast(msg, type);
            else if (typeof global.showAppToast === 'function') global.showAppToast(msg, type || 'success');
            else {
                var st = document.getElementById('journal-input-status');
                if (st) st.textContent = msg;
            }
        }

        function el(tag, className, text) {
            var node = document.createElement(tag);
            if (className) node.className = className;
            if (text !== undefined && text !== null) node.textContent = text;
            return node;
        }

        async function api(url, method, body) {
            var opts = {
                method: method || 'GET',
                headers: { 'X-CSRFToken': csrfToken, 'Accept': 'application/json' },
            };
            if (body !== undefined && body !== null) {
                opts.headers['Content-Type'] = 'application/json';
                opts.body = JSON.stringify(body);
            }
            var resp = await global.fetch(url, opts);
            var data = await resp.json().catch(function () { return {}; });
            if (!resp.ok || data.success === false) {
                throw new Error(data.error || ('请求失败 HTTP ' + resp.status));
            }
            return data;
        }

        // ---------- 标签页 ----------
        function setTab(name) {
            root.querySelectorAll('[data-agent-tab]').forEach(function (btn) {
                var active = btn.getAttribute('data-agent-tab') === name;
                btn.classList.toggle('active', active);
                btn.setAttribute('aria-selected', active ? 'true' : 'false');
            });
            root.querySelectorAll('[data-agent-panel]').forEach(function (panel) {
                panel.hidden = panel.getAttribute('data-agent-panel') !== name;
            });
        }
        root.querySelectorAll('[data-agent-tab]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                var name = btn.getAttribute('data-agent-tab');
                setTab(name);
                if (global.history && global.history.replaceState) {
                    global.history.replaceState(null, '', '#' + name);
                }
            });
        });
        try {
            var initialTab = new URLSearchParams(global.location.search).get('tab')
                || (global.location.hash || '').replace('#', '');
            if (initialTab && ['note', 'goals', 'settings'].indexOf(initialTab) !== -1) {
                setTab(initialTab);
            }
        } catch (e) {}

        // ---------- 打开统一速记弹窗（与底部「+」同一个编辑器） ----------
        var launchBtn = document.getElementById('open-quick-note-btn');
        if (launchBtn) {
            launchBtn.addEventListener('click', function () {
                if (typeof global.openMobileEditor === 'function') {
                    global.openMobileEditor();
                } else {
                    global.location.href = '/?openEditor=1';
                }
            });
        }
        global.addEventListener('quicknote:saved', function () {
            loadJournal();
            loadOverview();
        });
        global.addEventListener('quicknote:draft-saved', function () {
            loadJournal();
        });
        var noteStatus = 'published';
        root.querySelectorAll('[data-note-status]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                noteStatus = btn.getAttribute('data-note-status') || 'published';
                root.querySelectorAll('[data-note-status]').forEach(function (b) {
                    var on = b === btn;
                    b.classList.toggle('primary', on);
                    b.setAttribute('aria-pressed', on ? 'true' : 'false');
                });
                var dateBar = root.querySelector('.agent-date-bar');
                if (dateBar) dateBar.style.opacity = noteStatus === 'draft' ? '0.55' : '';
                var di = document.getElementById('journal-date');
                if (di) di.disabled = noteStatus === 'draft';
                loadJournal();
            });
        });

        // ---------- 统一随记时间线（最新在前） ----------
        function renderJournal(entries) {
            var list = document.getElementById('journal-list');
            if (!list) return;
            list.textContent = '';
            if (!entries || !entries.length) {
                list.appendChild(el('p', 'agent-muted', noteStatus === 'draft' ? '草稿箱里还没有未写完的随记。在弹窗里点「存草稿」就会出现在这里。' : '这一天还没有随记。点上方「+ 记一条随记」，或用手机底部「+」记一条。'));
                return;
            }
            entries.forEach(function (entry) {
                var item = el('div', 'agent-item');
                item.id = entry.entry_key || ('entry-' + entry.id);
                var meta = el('div', 'agent-item-meta');
                meta.appendChild(el('span', '', (entry.recorded_local || '').slice(11) || ''));
                meta.appendChild(el('span', 'agent-badge' + (entry.is_private ? ' private' : ''), entry.is_private ? '私密' : '公开'));
                if (!entry.is_published) meta.appendChild(el('span', 'agent-badge', '草稿'));
                if (entry.kind && entry.kind !== 'moment') meta.appendChild(el('span', '', { daily: '日结', review: '复盘', decision: '决定' }[entry.kind] || entry.kind));
                if (entry.source === 'voice') meta.appendChild(el('span', '', '语音'));
                if (entry.mood) meta.appendChild(el('span', '', entry.mood));
                (entry.tags || []).forEach(function (t) { meta.appendChild(el('span', '', '#' + t)); });
                item.appendChild(meta);

                item.appendChild(el('div', 'agent-text', entry.clean_text || ''));

                if (entry.has_audio && entry.audio_url) {
                    var audio = document.createElement('audio');
                    audio.controls = true;
                    audio.preload = 'none';
                    audio.src = entry.audio_url;
                    audio.style.cssText = 'width:100%;height:36px;margin-top:8px;';
                    item.appendChild(audio);
                }

                if (entry.raw_text && entry.raw_text !== entry.clean_text) {
                    var rawD = document.createElement('details');
                    rawD.className = 'agent-raw';
                    rawD.appendChild(el('summary', '', '查看语音原文'));
                    rawD.appendChild(el('div', '', entry.raw_text));
                    item.appendChild(rawD);
                }

                var ops = el('div', 'agent-item-ops');
                var editBtn = el('button', 'agent-btn small', '编辑');
                editBtn.addEventListener('click', function () {
                    if (item.querySelector('.agent-edit-area')) return;
                    var ta = document.createElement('textarea');
                    ta.className = 'agent-edit-area agent-input';
                    ta.rows = 3;
                    ta.style.cssText = 'width:100%;margin-top:8px;';
                    ta.value = entry.clean_text || '';
                    var saveBtn = el('button', 'agent-btn small primary', '保存');
                    var cancelBtn = el('button', 'agent-btn small', '取消');
                    saveBtn.style.cssText = 'margin:6px 6px 0 0;';
                    cancelBtn.style.cssText = 'margin-top:6px;';
                    saveBtn.addEventListener('click', async function () {
                        try {
                            await api('/api/agent/journal/' + entry.id, 'PATCH', {
                                origin: entry.origin || 'post',
                                clean_text: ta.value,
                            });
                            toast('已修改');
                            loadJournal();
                        } catch (e) { toast(e.message, 'error'); }
                    });
                    cancelBtn.addEventListener('click', function () {
                        ta.remove(); saveBtn.remove(); cancelBtn.remove();
                    });
                    item.appendChild(ta);
                    item.appendChild(saveBtn);
                    item.appendChild(cancelBtn);
                });
                ops.appendChild(editBtn);
                if (!entry.is_published) {
                    var finishBtn = el('button', 'agent-btn small primary', '记下');
                    finishBtn.style.marginLeft = '6px';
                    finishBtn.addEventListener('click', async function () {
                        try {
                            await api('/api/agent/journal/' + entry.id, 'PATCH', { is_published: true });
                            toast('已记下这条随记');
                            if (noteStatus === 'draft') { noteStatus = 'published'; }
                            loadJournal();
                        } catch (e) { toast(e.message, 'error'); }
                    });
                    ops.appendChild(finishBtn);
                }
                if (entry.origin === 'post' && entry.url) {
                    var detailLink = el('a', 'agent-btn small', '详情');
                    detailLink.href = entry.url;
                    ops.appendChild(detailLink);
                }
                item.appendChild(ops);
                list.appendChild(item);
            });
        }

        function currentDateInput() {
            return document.getElementById('journal-date').value || serverToday;
        }

        async function loadJournal() {
            var date = currentDateInput();
            try {
                var q = noteStatus === 'draft'
                    ? '?status=draft&limit=100&desc=1'
                    : '?date=' + encodeURIComponent(date) + '&desc=1&status=' + encodeURIComponent(noteStatus);
                var data = await api(urls.journalUrl + q);
                if (data.today) serverToday = data.today;
                renderJournal(data.entries || []);
                var label = document.getElementById('journal-count-label');
                if (noteStatus === 'draft') {
                    if (label) label.textContent = '草稿箱 · 共 ' + (data.entries || []).length + ' 条草稿（点开「编辑」可修改并保存，点「记下」完成）';
                } else {
                    var d = date === serverToday ? ('今天（' + date.slice(5).replace('-', '月') + '日）') : date;
                    if (label) label.textContent = d + ' · 共 ' + (data.entries || []).length + ' 条';
                }
            } catch (e) {
                toast(e.message, 'error');
            }
        }

        var dateInput = document.getElementById('journal-date');
        if (dateInput) dateInput.addEventListener('change', loadJournal);
        var prevBtn = document.getElementById('journal-prev-day');
        if (prevBtn) prevBtn.addEventListener('click', function () {
            dateInput.value = shiftLocalDate(currentDateInput(), -1);
            loadJournal();
        });
        var nextBtn = document.getElementById('journal-next-day');
        if (nextBtn) nextBtn.addEventListener('click', function () {
            dateInput.value = shiftLocalDate(currentDateInput(), 1);
            loadJournal();
        });
        var todayBtn = document.getElementById('journal-today-btn');
        if (todayBtn) todayBtn.addEventListener('click', function () {
            dateInput.value = serverToday;
            loadJournal();
        });

        // ---------- 目标与提醒 ----------
        function statusLabel(s) {
            return { active: '进行中', proposed: '待确认', paused: '已暂停', done: '已完成', dropped: '已放弃' }[s] || s;
        }
        function horizonLabel(h) { return { quarter: '季度', month: '月度', year: '年度' }[h] || h; }

        function renderGoals(goals) {
            var box = document.getElementById('goals-list');
            if (!box) return;
            box.textContent = '';
            var shown = (goals || []).filter(function (g) { return g.status !== 'dropped'; });
            var proposedCount = shown.filter(function (g) { return g.status === 'proposed'; }).length;
            var badge = root.querySelector('[data-goals-badge]');
            if (badge) {
                badge.hidden = proposedCount === 0;
                badge.textContent = String(proposedCount);
            }
            if (!shown.length) {
                box.appendChild(el('p', 'agent-muted', '还没有目标。'));
                return;
            }
            shown.forEach(function (g) {
                var item = el('div', 'agent-item');
                var meta = el('div', 'agent-item-meta');
                meta.appendChild(el('span', 'agent-badge' + (g.status === 'proposed' ? ' proposed' : ''), statusLabel(g.status)));
                meta.appendChild(el('span', '', horizonLabel(g.horizon)));
                item.appendChild(meta);
                item.appendChild(el('div', 'agent-text', g.title));
                if (g.target_value) {
                    var pct = Math.min(100, Math.max(0, (Number(g.current_value || 0) / Number(g.target_value)) * 100));
                    var bar = el('div', 'agent-goal-bar');
                    var fill = document.createElement('div');
                    fill.style.width = pct.toFixed(1) + '%';
                    bar.appendChild(fill);
                    item.appendChild(bar);
                    item.appendChild(el('div', 'agent-muted', (g.current_value || 0) + ' / ' + g.target_value + ' ' + (g.metric || '')));
                }
                (g.notes || []).slice(-2).forEach(function (n) {
                    item.appendChild(el('div', 'agent-muted', '· ' + (n.text || '')));
                });

                var ops = el('div', 'agent-item-ops');
                if (g.status === 'proposed') {
                    var okBtn = el('button', 'agent-btn small primary', '确认启用');
                    var noBtn = el('button', 'agent-btn small', '忽略');
                    okBtn.addEventListener('click', function () { confirmGoal(g.id, true); });
                    noBtn.addEventListener('click', function () { confirmGoal(g.id, false); });
                    ops.appendChild(okBtn); ops.appendChild(noBtn);
                } else if (g.status === 'active' || g.status === 'paused') {
                    var noteInput = document.createElement('input');
                    noteInput.type = 'text';
                    noteInput.placeholder = '补一句进展…';
                    noteInput.className = 'agent-input';
                    noteInput.style.cssText = 'flex:1;min-width:130px;font-size:15px;padding:7px 9px;';
                    var noteBtn = el('button', 'agent-btn small', '记进展');
                    noteBtn.addEventListener('click', async function () {
                        var val = noteInput.value.trim();
                        if (!val) { noteInput.focus(); return; }
                        try {
                            await api('/api/agent/goals/' + g.id, 'PATCH', { note: val });
                            toast('已记下进展');
                            loadOverview();
                        } catch (e) { toast(e.message, 'error'); }
                    });
                    ops.appendChild(noteInput); ops.appendChild(noteBtn);
                    if (g.status === 'active') {
                        var doneBtn = el('button', 'agent-btn small', '完成');
                        doneBtn.addEventListener('click', async function () {
                            await api('/api/agent/goals/' + g.id, 'PATCH', { status: 'done' });
                            loadOverview();
                        });
                        ops.appendChild(doneBtn);
                    }
                }
                item.appendChild(ops);
                box.appendChild(item);
            });
        }

        async function confirmGoal(id, approve) {
            try {
                await api('/api/agent/goals/' + id + '/confirm', 'POST', { approve: approve });
                toast(approve ? '目标已启用' : '已忽略提案');
                loadOverview();
            } catch (e) { toast(e.message, 'error'); }
        }

        var goalAddBtn = document.getElementById('goal-add-btn');
        if (goalAddBtn) goalAddBtn.addEventListener('click', async function () {
            var title = document.getElementById('goal-title').value.trim();
            if (!title) { toast('请填写目标标题', 'error'); return; }
            var targetRaw = document.getElementById('goal-target').value;
            try {
                await api(urls.goalsUrl, 'POST', {
                    title: title, horizon: document.getElementById('goal-horizon').value,
                    target_value: targetRaw ? Number(targetRaw) : null,
                    metric: document.getElementById('goal-metric').value,
                });
                document.getElementById('goal-title').value = '';
                loadOverview();
            } catch (e) { toast(e.message, 'error'); }
        });

        function renderReminders(reminders) {
            var box = document.getElementById('reminders-list');
            if (!box) return;
            box.textContent = '';
            if (!reminders || !reminders.length) {
                box.appendChild(el('p', 'agent-muted', '暂无待触发提醒。'));
                return;
            }
            reminders.forEach(function (r) {
                var item = el('div', 'agent-item');
                var metaText = (r.remind_local || r.remind_at) + (r.repeat_label ? '（' + r.repeat_label + '）' : '') + ' 提醒';
                item.appendChild(el('div', 'agent-item-meta', metaText));
                item.appendChild(el('div', 'agent-text', r.content));
                var ops = el('div', 'agent-item-ops');
                var doneBtn = el('button', 'agent-btn small', '完成');
                var cancelBtn = el('button', 'agent-btn small', '取消');
                doneBtn.addEventListener('click', function () { changeReminder(r.id, 'done'); });
                cancelBtn.addEventListener('click', function () { changeReminder(r.id, 'cancelled'); });
                ops.appendChild(doneBtn); ops.appendChild(cancelBtn);
                item.appendChild(ops);
                box.appendChild(item);
            });
        }

        async function changeReminder(id, status) {
            try {
                await api('/api/agent/reminders/' + id, 'PATCH', { status: status });
                loadOverview();
            } catch (e) { toast(e.message, 'error'); }
        }

        var remAddBtn = document.getElementById('reminder-add-btn');
        if (remAddBtn) remAddBtn.addEventListener('click', async function () {
            var content = document.getElementById('reminder-content').value.trim();
            var timeRaw = document.getElementById('reminder-time').value;
            if (!content || !timeRaw) { toast('请填写提醒内容和时间', 'error'); return; }
            try {
                await api(urls.remindersUrl, 'POST', { content: content, remind_at: timeRaw.replace('T', ' ') });
                document.getElementById('reminder-content').value = '';
                toast('已设好提醒');
                loadOverview();
            } catch (e) { toast(e.message, 'error'); }
        });

        // ---------- 简报与设置 ----------
        function syncNotifyFields(providerVal) {
            var wrap = document.getElementById('telegram-chat-wrap');
            if (wrap) wrap.style.display = providerVal === 'telegram' ? 'flex' : 'none';
        }

        function fillPrefs(prefs, data) {
            var setVal = function (id, v) { var n = document.getElementById(id); if (n) n.value = v || ''; };
            var setChk = function (id, v) { var n = document.getElementById(id); if (n) n.checked = !!v; };
            setChk('pref-morning-enabled', prefs.morning_briefing_enabled);
            setVal('pref-morning-time', prefs.morning_briefing_time || '07:30');
            setChk('pref-evening-enabled', prefs.evening_review_enabled);
            setVal('pref-evening-time', prefs.evening_review_time || '22:00');
            setChk('pref-weekly-enabled', prefs.weekly_audit_enabled);
            setVal('pref-notify-provider', prefs.notify_provider || '');
            setVal('pref-webhook-url', prefs.notify_webhook_url || '');
            setVal('pref-telegram-chat-id', prefs.notify_telegram_chat_id || '');
            syncNotifyFields(prefs.notify_provider || '');
            setVal('pref-fast-model', data.fast_model || '');
            setVal('pref-reason-model', data.reason_model || '');
        }

        // ---------- 自定义周期任务 ----------
        var editingTaskId = null;

        function selectedTaskWeekdays() {
            var out = [];
            document.querySelectorAll('[data-task-weekday]:checked').forEach(function (box) {
                out.push(Number(box.getAttribute('data-task-weekday')));
            });
            return out.sort(function (a, b) { return a - b; });
        }

        function setTaskWeekdays(list) {
            var map = {};
            (list || []).forEach(function (w) { map[Number(w)] = true; });
            document.querySelectorAll('[data-task-weekday]').forEach(function (box) {
                box.checked = !!map[Number(box.getAttribute('data-task-weekday'))];
            });
        }

        function syncTaskWeekdayVisibility() {
            var wrap = document.getElementById('task-weekdays-wrap');
            var rep = document.getElementById('task-repeat');
            if (wrap && rep) wrap.style.display = rep.value === 'weekly' ? 'flex' : 'none';
        }

        function resetTaskForm() {
            editingTaskId = null;
            ['task-title', 'task-prompt'].forEach(function (id) {
                var n = document.getElementById(id); if (n) n.value = '';
            });
            var rep = document.getElementById('task-repeat'); if (rep) rep.value = 'daily';
            var tm = document.getElementById('task-time'); if (tm) tm.value = '09:00';
            var push = document.getElementById('task-push'); if (push) push.checked = true;
            setTaskWeekdays([0]);
            var addBtn = document.getElementById('task-add-btn'); if (addBtn) addBtn.textContent = '保存周期任务';
            var cancelBtn = document.getElementById('task-cancel-edit-btn'); if (cancelBtn) cancelBtn.style.display = 'none';
            syncTaskWeekdayVisibility();
        }

        function renderScheduledTasks(tasks) {
            var box = document.getElementById('tasks-list');
            if (!box) return;
            box.textContent = '';
            if (!tasks || !tasks.length) {
                box.appendChild(el('p', 'agent-muted', '还没有周期任务。你也可以直接在伴侣对话里说“每周一早上帮我复盘上周写作”，再到这里微调时间。'));
                return;
            }
            tasks.forEach(function (t) {
                var item = el('div', 'agent-item');
                var meta = (t.enabled ? '' : '【已暂停】') + (t.repeat_label || '') + ' ' + (t.time_of_day || '') + (t.push_enabled ? ' · 推送手机' : ' · 仅写对话');
                if (t.last_run_at) meta += ' · 上次运行 ' + String(t.last_run_at).slice(5, 16);
                item.appendChild(el('div', 'agent-item-meta', meta));
                var body = el('div', 'agent-text');
                var strong = document.createElement('strong');
                strong.textContent = t.title || '未命名任务';
                body.appendChild(strong);
                body.appendChild(el('div', 'agent-muted', t.prompt || ''));
                item.appendChild(body);

                var ops = el('div', 'agent-item-ops');
                var runBtn = el('button', 'agent-btn small primary', '立即运行');
                runBtn.type = 'button';
                runBtn.addEventListener('click', async function () {
                    var resultBox = document.getElementById('task-run-result');
                    runBtn.disabled = true;
                    runBtn.textContent = '运行中…';
                    if (resultBox) { resultBox.style.display = 'block'; resultBox.textContent = '正在按任务指令查资料与整理（可能需要十几秒）…'; }
                    try {
                        var data = await api('/api/agent/tasks/' + t.id + '/run', 'POST', {});
                        var res = data.result || {};
                        if (resultBox) {
                            resultBox.classList.add('companion-message-content', 'is-markdown');
                            if (res.silent) {
                                resultBox.textContent = '本次按约定没有需要汇报的新内容（保持安静，未发消息）。';
                            } else if (res.content_html) {
                                resultBox.innerHTML = res.content_html;
                                resultBox.appendChild(el('p', 'agent-muted', '已同步发进伴侣对话。'));
                            } else {
                                resultBox.textContent = res.content || '';
                            }
                        }
                    } catch (e) {
                        if (resultBox) resultBox.textContent = '运行失败：' + e.message;
                    } finally {
                        runBtn.disabled = false;
                        runBtn.textContent = '立即运行';
                    }
                });
                var editBtn = el('button', 'agent-btn small', '编辑');
                editBtn.type = 'button';
                editBtn.addEventListener('click', function () {
                    editingTaskId = t.id;
                    document.getElementById('task-title').value = t.title || '';
                    document.getElementById('task-prompt').value = t.prompt || '';
                    document.getElementById('task-repeat').value = t.repeat_type || 'daily';
                    document.getElementById('task-time').value = t.time_of_day || '09:00';
                    document.getElementById('task-push').checked = !!t.push_enabled;
                    setTaskWeekdays(t.weekdays || []);
                    document.getElementById('task-add-btn').textContent = '保存修改';
                    document.getElementById('task-cancel-edit-btn').style.display = '';
                    syncTaskWeekdayVisibility();
                    document.getElementById('task-title').focus();
                });
                var toggleBtn = el('button', 'agent-btn small', t.enabled ? '暂停' : '开启');
                toggleBtn.type = 'button';
                toggleBtn.addEventListener('click', async function () {
                    try {
                        await api('/api/agent/tasks/' + t.id, 'PATCH', { enabled: !t.enabled });
                        loadOverview();
                    } catch (e) { toast(e.message, 'error'); }
                });
                var delBtn = el('button', 'agent-btn small', '删除');
                delBtn.type = 'button';
                delBtn.addEventListener('click', async function () {
                    if (!global.confirm('确定删除周期任务「' + t.title + '」吗？')) return;
                    try {
                        await api('/api/agent/tasks/' + t.id, 'DELETE');
                        if (editingTaskId === t.id) resetTaskForm();
                        loadOverview();
                    } catch (e) { toast(e.message, 'error'); }
                });
                ops.appendChild(runBtn); ops.appendChild(editBtn); ops.appendChild(toggleBtn); ops.appendChild(delBtn);
                item.appendChild(ops);
                box.appendChild(item);
            });
        }

        function fillCompanionForm(comp) {
            var setVal = function (id, v) { var n = document.getElementById(id); if (n && document.activeElement !== n) n.value = v || ''; };
            var setChk = function (id, v) { var n = document.getElementById(id); if (n && document.activeElement !== n) n.checked = !!v; };
            setVal('persona-preferred-name', comp.preferred_name || '');
            setVal('persona-about-user', comp.about_user || '');
            setVal('persona-prompt', comp.persona_prompt || '');
            setVal('persona-chat-model', comp.chat_model || '');
            setVal('persona-vision-enabled', comp.vision_enabled || 'auto');
            setChk('persona-proactive-enabled', comp.proactive_enabled !== false);
        }

        var taskRepeatSel = document.getElementById('task-repeat');
        if (taskRepeatSel) taskRepeatSel.addEventListener('change', syncTaskWeekdayVisibility);

        var taskCancelBtn = document.getElementById('task-cancel-edit-btn');
        if (taskCancelBtn) taskCancelBtn.addEventListener('click', resetTaskForm);

        var taskAddBtn = document.getElementById('task-add-btn');
        if (taskAddBtn) taskAddBtn.addEventListener('click', async function () {
            var statusEl = document.getElementById('tasks-status');
            var promptVal = document.getElementById('task-prompt').value.trim();
            if (!promptVal) { toast('请填写任务指令（要让我做什么）', 'error'); return; }
            var body = {
                title: document.getElementById('task-title').value.trim(),
                prompt: promptVal,
                repeat_type: document.getElementById('task-repeat').value,
                time_of_day: document.getElementById('task-time').value || '09:00',
                weekdays: selectedTaskWeekdays(),
                push_enabled: document.getElementById('task-push').checked,
            };
            taskAddBtn.disabled = true;
            try {
                if (editingTaskId) {
                    await api('/api/agent/tasks/' + editingTaskId, 'PATCH', body);
                } else {
                    await api('/api/agent/tasks', 'POST', body);
                }
                if (statusEl) statusEl.textContent = '已保存。';
                resetTaskForm();
                loadOverview();
            } catch (e) {
                if (statusEl) statusEl.textContent = e.message;
            } finally {
                taskAddBtn.disabled = false;
            }
        });

        var personaSaveBtn = document.getElementById('persona-save-btn');
        if (personaSaveBtn) personaSaveBtn.addEventListener('click', async function () {
            var statusEl = document.getElementById('persona-status');
            personaSaveBtn.disabled = true;
            try {
                await api('/api/companion/settings', 'POST', {
                    preferred_name: document.getElementById('persona-preferred-name').value,
                    about_user: document.getElementById('persona-about-user').value,
                    persona_prompt: document.getElementById('persona-prompt').value,
                    chat_model: document.getElementById('persona-chat-model').value,
                    vision_enabled: document.getElementById('persona-vision-enabled').value,
                    proactive_enabled: document.getElementById('persona-proactive-enabled').checked,
                });
                if (statusEl) statusEl.textContent = '已保存，下一轮对话立即生效。';
            } catch (e) {
                if (statusEl) statusEl.textContent = e.message;
            } finally {
                personaSaveBtn.disabled = false;
            }
        });

        function renderRuns(runs, summary) {
            var pills = document.getElementById('run-summary-pills');
            if (pills && summary) {
                pills.textContent = '';
                pills.appendChild(el('span', '', '近7天 ' + summary.total_runs + ' 次（失败 ' + summary.failed_runs + '）'));
                pills.appendChild(el('span', '', 'Tokens ' + summary.tokens));
                pills.appendChild(el('span', '', '成本 ' + summary.cost));
                pills.appendChild(el('span', '', '均耗时 ' + (summary.avg_latency_ms || 0) + 'ms'));
            }
            var tbody = document.getElementById('runs-tbody');
            if (!tbody) return;
            tbody.textContent = '';
            (runs || []).slice(0, 10).forEach(function (r) {
                var tr = document.createElement('tr');
                tr.appendChild(el('td', '', String(r.created_at || '').slice(5, 16)));
                tr.appendChild(el('td', '', r.run_type));
                tr.appendChild(el('td', '', r.model || '-'));
                tr.appendChild(el('td', '', String((r.input_tokens || 0) + (r.output_tokens || 0))));
                tr.appendChild(el('td', '', (r.latency_ms || 0) + 'ms'));
                var tools = (r.tool_calls || []).map(function (t) { return t.name; }).filter(Boolean);
                tr.appendChild(el('td', '', r.status === 'ok' ? ('✓ ' + (tools.length ? tools.join(', ') : '直接回复')) : ('✗ ' + (r.error || r.status))));
                tbody.appendChild(tr);
            });
        }

        async function loadOverview() {
            try {
                var data = await api(urls.overviewUrl);
                renderGoals(data.goals || []);
                renderReminders(data.reminders || []);
                renderRuns(data.recent_runs || [], data.run_summary || {});
                fillPrefs(data.prefs || {}, data);
                renderScheduledTasks(data.scheduled_tasks || []);
                fillCompanionForm(data.companion || {});
            } catch (e) {
                toast(e.message, 'error');
            }
        }

        var notifySelect = document.getElementById('pref-notify-provider');
        if (notifySelect) notifySelect.addEventListener('change', function () { syncNotifyFields(notifySelect.value); });

        var prefsSaveBtn = document.getElementById('prefs-save-btn');
        if (prefsSaveBtn) prefsSaveBtn.addEventListener('click', async function () {
            var statusEl = document.getElementById('prefs-status');
            try {
                await api(urls.prefsUrl, 'POST', {
                    morning_briefing_enabled: document.getElementById('pref-morning-enabled').checked,
                    morning_briefing_time: document.getElementById('pref-morning-time').value,
                    evening_review_enabled: document.getElementById('pref-evening-enabled').checked,
                    evening_review_time: document.getElementById('pref-evening-time').value,
                    weekly_audit_enabled: document.getElementById('pref-weekly-enabled').checked,
                    notify_provider: notifySelect.value,
                    notify_webhook_url: document.getElementById('pref-webhook-url').value,
                    notify_telegram_chat_id: document.getElementById('pref-telegram-chat-id').value,
                });
                statusEl.textContent = '已保存。';
            } catch (e) { statusEl.textContent = e.message; }
        });

        var modelPrefsBtn = document.getElementById('model-prefs-save-btn');
        if (modelPrefsBtn) modelPrefsBtn.addEventListener('click', async function () {
            try {
                await api(urls.prefsUrl, 'POST', {
                    fast_model: document.getElementById('pref-fast-model').value,
                    reason_model: document.getElementById('pref-reason-model').value,
                    asr_model: document.getElementById('pref-asr-model').value,
                });
                toast('已保存模型配置');
                loadOverview();
            } catch (e) { toast(e.message, 'error'); }
        });

        var pushTestBtn = document.getElementById('push-test-btn');
        if (pushTestBtn) pushTestBtn.addEventListener('click', async function () {
            var statusEl = document.getElementById('prefs-status');
            statusEl.textContent = '正在发送测试推送…';
            try {
                var data = await api(urls.pushTestUrl, 'POST', {});
                var res = data.push || {};
                statusEl.textContent = data.sent ? '✅ 测试推送已发出' : ('未发出：' + (res.error || res.reason || '请检查配置'));
            } catch (e) { statusEl.textContent = e.message; }
        });

        root.querySelectorAll('[data-run-briefing]').forEach(function (btn) {
            btn.addEventListener('click', async function () {
                var box = document.getElementById('briefing-result');
                btn.disabled = true;
                box.style.display = 'block';
                box.textContent = '正在生成（模型思考中，请稍候）…';
                try {
                    var data = await api(urls.briefingUrl, 'POST', { kind: btn.getAttribute('data-run-briefing'), push: false });
                    var res = data.result || {};
                    box.classList.add('companion-message-content', 'is-markdown');
                    if (res.content_html) {
                        box.innerHTML = res.content_html;
                        box.appendChild(el('p', 'agent-muted', '已同步写入伴侣对话流。'));
                    } else {
                        box.textContent = res.content || '';
                    }
                    loadOverview();
                } catch (e) {
                    box.textContent = '生成失败：' + e.message;
                } finally {
                    btn.disabled = false;
                }
            });
        });

        loadJournal();
        loadOverview();
    });
})(window);
