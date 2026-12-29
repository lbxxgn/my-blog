(function (global) {
    'use strict';

    function ready(fn) {
        if (global.document.readyState === 'loading') {
            global.document.addEventListener('DOMContentLoaded', fn);
        } else {
            fn();
        }
    }

    ready(function () {
        var root = document.getElementById('agent-app');
        if (!root || !root.dataset.overviewUrl) return;

        var urls = root.dataset;
        var csrfToken = (document.querySelector('meta[name="csrf_token"]') || {}).content || '';
        var currentEntries = [];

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

        async function api(url, method, body, isForm) {
            var opts = {
                method: method || 'GET',
                headers: { 'X-CSRFToken': csrfToken, 'Accept': 'application/json' },
            };
            if (body !== undefined && body !== null) {
                if (isForm) {
                    opts.body = body;
                } else {
                    opts.headers['Content-Type'] = 'application/json';
                    opts.body = JSON.stringify(body);
                }
            }
            var resp = await global.fetch(url, opts);
            var data = await resp.json().catch(function () { return {}; });
            if (!resp.ok || data.success === false) {
                throw new Error(data.error || ('请求失败 HTTP ' + resp.status));
            }
            return data;
        }

        function fmtTime(isoStr) {
            if (!isoStr) return '';
            var s = String(isoStr).replace('T', ' ');
            return s.slice(11, 16) || s.slice(0, 16);
        }

        // ---------- Journal timeline ----------
        function renderJournal(entries) {
            currentEntries = entries || [];
            var box = document.getElementById('journal-list');
            if (!box) return;
            box.textContent = '';
            if (!currentEntries.length) {
                box.appendChild(el('p', 'agent-muted', '这一天还没有记录。在左边写一句，或按录音直接说一段吧。'));
                return;
            }
            currentEntries.forEach(function (entry) {
                var item = el('div', 'agent-item');
                item.id = 'journal-' + entry.id;
                var meta = el('div', 'agent-item-meta');
                meta.appendChild(el('span', '', (entry.recorded_local || '').slice(11) || fmtTime(entry.recorded_at)));
                meta.appendChild(el('span', 'agent-badge', kindLabel(entry.kind)));
                if (entry.source === 'voice') meta.appendChild(el('span', 'agent-badge', '语音'));
                if (entry.mood) meta.appendChild(el('span', '', '心情：' + entry.mood));
                (entry.tags || []).forEach(function (t) { meta.appendChild(el('span', '', '#' + t)); });
                item.appendChild(meta);

                var textNode = el('div', 'agent-text', entry.clean_text || '');
                item.appendChild(textNode);

                if (entry.has_audio && entry.audio_url) {
                    var audio = document.createElement('audio');
                    audio.controls = true;
                    audio.preload = 'none';
                    audio.src = entry.audio_url;
                    audio.style.cssText = 'width:100%;height:34px;margin-top:6px;';
                    item.appendChild(audio);
                }

                var ops = el('div', 'agent-inline-row');
                ops.style.marginTop = '6px';
                var editBtn = el('button', 'agent-btn', '编辑整理稿');
                var rawBtn = entry.raw_text && entry.raw_text !== entry.clean_text ? el('button', 'agent-btn', '看语音原文') : null;
                ops.appendChild(editBtn);
                if (rawBtn) ops.appendChild(rawBtn);
                item.appendChild(ops);

                editBtn.addEventListener('click', function () {
                    if (item.querySelector('.agent-edit-area')) return;
                    var ta = document.createElement('textarea');
                    ta.className = 'agent-edit-area';
                    ta.rows = 3;
                    ta.style.cssText = 'width:100%;margin-top:6px;padding:8px;border:1px solid #ccc;border-radius:8px;box-sizing:border-box;';
                    ta.value = entry.clean_text || '';
                    var saveBtn = el('button', 'agent-btn primary', '保存修改');
                    saveBtn.style.marginTop = '6px';
                    saveBtn.addEventListener('click', async function () {
                        try {
                            await api('/api/agent/journal/' + entry.id, 'PATCH', { clean_text: ta.value });
                            toast('已更新这条记录');
                            loadJournal();
                        } catch (e) { toast(e.message, 'error'); }
                    });
                    item.appendChild(ta);
                    item.appendChild(saveBtn);
                });
                if (rawBtn) {
                    rawBtn.addEventListener('click', function () {
                        alert('语音识别原文：\n\n' + (entry.raw_text || ''));
                    });
                }
                box.appendChild(item);
            });
        }

        function kindLabel(kind) {
            return { moment: '片段', daily: '日结', review: '复盘', decision: '决定' }[kind] || kind;
        }

        async function loadJournal() {
            var dateInput = document.getElementById('journal-date');
            var date = dateInput ? dateInput.value : urls.today;
            try {
                var data = await api(urls.journalUrl + '?date=' + encodeURIComponent(date));
                renderJournal(data.entries || []);
            } catch (e) {
                toast(e.message, 'error');
            }
        }

        // ---------- Overview: goals, reminders, runs, prefs ----------
        function renderReminders(reminders) {
            var box = document.getElementById('reminders-list');
            if (!box) return;
            box.textContent = '';
            if (!reminders || !reminders.length) {
                box.appendChild(el('p', 'agent-muted', '暂无待触发提醒。也可以直接在伴侣聊天里说“明早 9 点提醒我…”'));
                return;
            }
            reminders.forEach(function (r) {
                var item = el('div', 'agent-item');
                var meta = el('div', 'agent-item-meta', '将于 ' + (r.remind_local || r.remind_at) + ' 提醒');
                var content = el('div', 'agent-text', r.content);
                var ops = el('div', 'agent-inline-row');
                var doneBtn = el('button', 'agent-btn', '标记完成');
                var cancelBtn = el('button', 'agent-btn', '取消');
                doneBtn.addEventListener('click', function () { changeReminder(r.id, 'done'); });
                cancelBtn.addEventListener('click', function () { changeReminder(r.id, 'cancelled'); });
                ops.appendChild(doneBtn);
                ops.appendChild(cancelBtn);
                item.appendChild(meta);
                item.appendChild(content);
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

        function renderGoals(goals) {
            var box = document.getElementById('goals-list');
            if (!box) return;
            box.textContent = '';
            var shown = (goals || []).filter(function (g) { return g.status !== 'dropped'; });
            if (!shown.length) {
                box.appendChild(el('p', 'agent-muted', '还没有目标。可以手动建一个，或让伴侣根据近期记录向你提案。'));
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
                    item.appendChild(el('div', 'agent-muted', '进度：' + (g.current_value || 0) + ' / ' + g.target_value + ' ' + (g.metric || '')));
                }

                (g.notes || []).slice(-2).forEach(function (n) {
                    item.appendChild(el('div', 'agent-muted', '· ' + (n.text || '')));
                });

                var ops = el('div', 'agent-inline-row');
                ops.style.marginTop = '6px';
                if (g.status === 'proposed') {
                    var okBtn = el('button', 'agent-btn primary', '确认启用');
                    var noBtn = el('button', 'agent-btn', '忽略');
                    okBtn.addEventListener('click', function () { confirmGoal(g.id, true); });
                    noBtn.addEventListener('click', function () { confirmGoal(g.id, false); });
                    ops.appendChild(okBtn);
                    ops.appendChild(noBtn);
                } else if (g.status === 'active' || g.status === 'paused') {
                    var noteInput = document.createElement('input');
                    noteInput.type = 'text';
                    noteInput.placeholder = '补一句实际进展…';
                    var noteBtn = el('button', 'agent-btn', '记进展');
                    noteBtn.addEventListener('click', async function () {
                        var val = noteInput.value.trim();
                        if (!val) { noteInput.focus(); return; }
                        try {
                            await api('/api/agent/goals/' + g.id, 'PATCH', { note: val });
                            toast('已记下目标进展');
                            loadOverview();
                        } catch (e) { toast(e.message, 'error'); }
                    });
                    ops.appendChild(noteInput);
                    ops.appendChild(noteBtn);
                    if (g.status === 'active') {
                        var doneBtn = el('button', 'agent-btn', '标记完成');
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

        function statusLabel(s) {
            return { active: '进行中', proposed: '待确认提案', paused: '已暂停', done: '已完成', dropped: '已放弃' }[s] || s;
        }
        function horizonLabel(h) {
            return { quarter: '季度目标', month: '月度目标', year: '年度目标' }[h] || h;
        }

        async function confirmGoal(id, approve) {
            try {
                await api('/api/agent/goals/' + id + '/confirm', 'POST', { approve: approve });
                toast(approve ? '目标已正式启用' : '已忽略这条提案');
                loadOverview();
            } catch (e) { toast(e.message, 'error'); }
        }

        function renderRuns(runs, summary) {
            var pills = document.getElementById('run-summary-pills');
            if (pills && summary) {
                pills.textContent = '';
                pills.appendChild(el('span', '', '近7天运行 ' + summary.total_runs + ' 次（失败 ' + summary.failed_runs + '）'));
                pills.appendChild(el('span', '', 'Tokens ' + summary.tokens));
                pills.appendChild(el('span', '', '缓存命中 ' + (summary.cached_tokens || 0)));
                pills.appendChild(el('span', '', '估算成本 ' + summary.cost));
                pills.appendChild(el('span', '', '平均耗时 ' + (summary.avg_latency_ms || 0) + 'ms'));
            }
            var tbody = document.getElementById('runs-tbody');
            if (!tbody) return;
            tbody.textContent = '';
            (runs || []).slice(0, 12).forEach(function (r) {
                var tr = document.createElement('tr');
                tr.appendChild(el('td', '', String(r.created_at || '').slice(5, 16)));
                tr.appendChild(el('td', '', r.run_type));
                tr.appendChild(el('td', '', r.model || '-'));
                tr.appendChild(el('td', '', String((r.input_tokens || 0) + (r.output_tokens || 0))));
                tr.appendChild(el('td', '', (r.latency_ms || 0) + 'ms'));
                var tools = (r.tool_calls || []).map(function (t) { return t.name; }).filter(Boolean);
                var statusText = r.status === 'ok' ? ('✓ ' + (tools.length ? tools.join(', ') : '直接回复')) : ('✗ ' + (r.error || r.status));
                tr.appendChild(el('td', '', statusText));
                tbody.appendChild(tr);
            });
        }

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

        async function loadOverview() {
            try {
                var data = await api(urls.overviewUrl);
                renderGoals(data.goals || []);
                renderReminders(data.reminders || []);
                renderRuns(data.recent_runs || [], data.run_summary || {});
                fillPrefs(data.prefs || {}, data);
            } catch (e) {
                toast(e.message, 'error');
            }
        }

        // ---------- Wire controls ----------
        var journalSaveBtn = document.getElementById('journal-save-btn');
        if (journalSaveBtn) journalSaveBtn.addEventListener('click', async function () {
            var ta = document.getElementById('journal-input');
            var content = (ta.value || '').trim();
            if (!content) { ta.focus(); return; }
            journalSaveBtn.disabled = true;
            try {
                await api('/api/agent/journal', 'POST', {
                    content: content,
                    kind: document.getElementById('journal-kind').value,
                    mood: document.getElementById('journal-mood').value,
                });
                ta.value = '';
                document.getElementById('journal-input-status').textContent = '已记下。';
                loadJournal();
            } catch (e) {
                document.getElementById('journal-input-status').textContent = e.message;
            } finally {
                journalSaveBtn.disabled = false;
            }
        });

        var dateInput = document.getElementById('journal-date');
        if (dateInput) dateInput.addEventListener('change', loadJournal);
        var reloadBtn = document.getElementById('journal-reload-btn');
        if (reloadBtn) reloadBtn.addEventListener('click', loadJournal);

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

        var goalAddBtn = document.getElementById('goal-add-btn');
        if (goalAddBtn) goalAddBtn.addEventListener('click', async function () {
            var title = document.getElementById('goal-title').value.trim();
            if (!title) { toast('请填写目标标题', 'error'); return; }
            var targetRaw = document.getElementById('goal-target').value;
            try {
                await api(urls.goalsUrl, 'POST', {
                    title: title,
                    horizon: document.getElementById('goal-horizon').value,
                    target_value: targetRaw ? Number(targetRaw) : null,
                    metric: document.getElementById('goal-metric').value,
                });
                document.getElementById('goal-title').value = '';
                loadOverview();
            } catch (e) { toast(e.message, 'error'); }
        });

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
                statusEl.textContent = '已保存。内置调度器每分钟自动检查到点任务（外部 cron 也可指向 scripts/agent_scheduler.py）。';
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
                toast('模型分层与语音识别模型配置已保存');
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
                statusEl.textContent = data.sent
                    ? '✅ 测试推送已发出（渠道：' + (res.provider || '') + '）'
                    : ('未发出：' + (res.error || res.reason || '请检查渠道配置'));
            } catch (e) { statusEl.textContent = e.message; }
        });

        document.querySelectorAll('[data-run-briefing]').forEach(function (btn) {
            btn.addEventListener('click', async function () {
                var box = document.getElementById('briefing-result');
                btn.disabled = true;
                box.style.display = 'block';
                box.textContent = '正在生成（模型思考中，请稍候十几秒）…';
                try {
                    var data = await api(urls.briefingUrl, 'POST', { kind: btn.getAttribute('data-run-briefing'), push: false });
                    var res = data.result || {};
                    box.textContent = res.content + '\n\n（已同步写入伴侣对话流，去「和伴侣深聊」可查看。）';
                    loadOverview();
                } catch (e) {
                    box.textContent = '生成失败：' + e.message;
                } finally {
                    btn.disabled = false;
                }
            });
        });

        // ---------- Browser voice recording ----------
        var voiceBtn = document.getElementById('journal-voice-btn');
        var mediaRecorder = null;
        var audioChunks = [];
        if (voiceBtn) {
            voiceBtn.addEventListener('click', async function () {
                if (mediaRecorder && mediaRecorder.state === 'recording') {
                    mediaRecorder.stop();
                    return;
                }
                if (!global.navigator.mediaDevices || !global.MediaRecorder) {
                    toast('当前浏览器不支持网页录音，请用 Chrome/Safari 或手机端录音上传', 'error');
                    return;
                }
                try {
                    var stream = await navigator.mediaDevices.getUserMedia({ audio: true });
                    audioChunks = [];
                    var mime = global.MediaRecorder.isTypeSupported('audio/webm;codecs=opus') ? 'audio/webm;codecs=opus' : '';
                    mediaRecorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
                    mediaRecorder.ondataavailable = function (ev) { if (ev.data && ev.data.size) audioChunks.push(ev.data); };
                    mediaRecorder.onstop = async function () {
                        voiceBtn.classList.remove('is-recording');
                        voiceBtn.textContent = '🎙 开始录音';
                        stream.getTracks().forEach(function (t) { t.stop(); });
                        var blob = new Blob(audioChunks, { type: mediaRecorder.mimeType || 'audio/webm' });
                        if (blob.size < 100) { toast('录音太短或为空', 'error'); return; }
                        var st = document.getElementById('journal-input-status');
                        st.textContent = '正在上传语音并转写（可能需 10～30 秒）…';
                        voiceBtn.disabled = true;
                        try {
                            var fd = new FormData();
                            var ext = (mediaRecorder.mimeType || '').indexOf('mp4') >= 0 ? '.m4a' : '.webm';
                            fd.append('audio', blob, 'voice' + ext);
                            var resp = await global.fetch(urls.voiceUrl, {
                                method: 'POST',
                                headers: { 'X-CSRFToken': csrfToken },
                                body: fd,
                            });
                            var data = await resp.json();
                            if (!resp.ok || !data.success) throw new Error(data.error || '语音转写失败');
                            st.textContent = '语音已转写并记入事件流（原文：' + (data.raw_text || '').slice(0, 60) + '…）';
                            document.getElementById('journal-input').value = (data.entry && data.entry.clean_text) || '';
                            loadJournal();
                        } catch (err) {
                            st.textContent = err.message;
                        } finally {
                            voiceBtn.disabled = false;
                        }
                    };
                    mediaRecorder.start();
                    voiceBtn.classList.add('is-recording');
                    voiceBtn.textContent = '⏹ 停止并转写';
                    document.getElementById('journal-input-status').textContent = '正在录音…说完点“停止并转写”。';
                } catch (err) {
                    toast('无法打开麦克风：' + err.message, 'error');
                }
            });
        }

        loadJournal();
        loadOverview();
    });
})(window);
