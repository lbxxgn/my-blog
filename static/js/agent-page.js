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

    function localDateStr(d) {
        return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
    }

    function shiftLocalDate(dateStr, deltaDays) {
        var parts = String(dateStr || '').split('-').map(Number);
        if (parts.length !== 3 || !parts[0]) return dateStr;
        var d = new Date(parts[0], parts[1] - 1, parts[2] + deltaDays);
        return localDateStr(d);
    }

    function parseTags(raw) {
        var out = [];
        String(raw || '').split(/[,，\s#]+/).forEach(function (t) {
            var s = t.trim();
            if (s && out.indexOf(s) === -1 && out.length < 6) out.push(s);
        });
        return out;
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

        // ---------- 标签页切换 ----------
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
                setTab(btn.getAttribute('data-agent-tab'));
            });
        });

        // ---------- 记一笔：类型 chips ----------
        root.querySelectorAll('.agent-kind-chips .agent-chip').forEach(function (chip) {
            chip.addEventListener('click', function () {
                root.querySelectorAll('.agent-kind-chips .agent-chip').forEach(function (c) {
                    c.classList.remove('active');
                });
                chip.classList.add('active');
            });
        });

        function selectedKind() {
            var active = root.querySelector('.agent-kind-chips .agent-chip.active');
            return active ? active.getAttribute('data-kind') : 'moment';
        }

        function kindLabel(kind) {
            return { moment: '片段', daily: '日结', review: '复盘', decision: '决定' }[kind] || kind;
        }

        // ---------- 时间线（最新在前） ----------
        function renderJournal(entries) {
            var list = document.getElementById('journal-list');
            if (!list) return;
            list.textContent = '';
            if (!entries || !entries.length) {
                list.appendChild(el('p', 'agent-muted', '这一天还没有记录。在上方写一句，或者直接按「说话」记一段。'));
                return;
            }
            entries.forEach(function (entry) {
                var item = el('div', 'agent-item');
                item.id = 'journal-' + entry.id;
                var meta = el('div', 'agent-item-meta');
                meta.appendChild(el('span', '', (entry.recorded_local || '').slice(11) || String(entry.recorded_at || '').slice(11, 16)));
                meta.appendChild(el('span', 'agent-badge', kindLabel(entry.kind)));
                if (entry.source === 'voice') meta.appendChild(el('span', 'agent-badge', '语音'));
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
                    var rawDetails = document.createElement('details');
                    rawDetails.className = 'agent-raw';
                    rawDetails.appendChild(el('summary', '', '查看语音原文'));
                    rawDetails.appendChild(el('div', '', entry.raw_text));
                    item.appendChild(rawDetails);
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
                    saveBtn.style.marginTop = '6px';
                    cancelBtn.style.marginTop = '6px';
                    cancelBtn.style.marginLeft = '6px';
                    saveBtn.addEventListener('click', async function () {
                        try {
                            await api('/api/agent/journal/' + entry.id, 'PATCH', { clean_text: ta.value });
                            toast('已修改');
                            loadJournal();
                        } catch (e) { toast(e.message, 'error'); }
                    });
                    cancelBtn.addEventListener('click', function () {
                        ta.remove();
                        saveBtn.remove();
                        cancelBtn.remove();
                    });
                    item.appendChild(ta);
                    item.appendChild(saveBtn);
                    item.appendChild(cancelBtn);
                });
                ops.appendChild(editBtn);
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
                var data = await api(urls.journalUrl + '?date=' + encodeURIComponent(date) + '&desc=1');
                if (data.today) serverToday = data.today;
                renderJournal(data.entries || []);
                var label = document.getElementById('journal-count-label');
                var d = date === serverToday ? ('今天（' + date.slice(5).replace('-', '月') + '日）') : date;
                if (label) label.textContent = d + ' · 共 ' + (data.entries || []).length + ' 条';
            } catch (e) {
                toast(e.message, 'error');
            }
        }

        var saveJournalBtn = document.getElementById('journal-save-btn');
        if (saveJournalBtn) {
            saveJournalBtn.addEventListener('click', async function () {
                var ta = document.getElementById('journal-input');
                var content = (ta.value || '').trim();
                if (!content) { ta.focus(); return; }
                saveJournalBtn.disabled = true;
                var statusEl = document.getElementById('journal-input-status');
                try {
                    await api('/api/agent/journal', 'POST', {
                        content: content,
                        kind: selectedKind(),
                        mood: document.getElementById('journal-mood').value,
                        tags: parseTags(document.getElementById('journal-tags').value),
                    });
                    ta.value = '';
                    document.getElementById('journal-mood').value = '';
                    document.getElementById('journal-tags').value = '';
                    document.getElementById('composer-more').open = false;
                    document.getElementById('journal-date').value = serverToday;
                    statusEl.textContent = '已记下 ✓';
                    loadJournal();
                    setTimeout(function () {
                        if (statusEl.textContent === '已记下 ✓') statusEl.textContent = '';
                    }, 3000);
                } catch (e) {
                    statusEl.textContent = e.message;
                } finally {
                    saveJournalBtn.disabled = false;
                }
            });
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

        // ---------- 语音录音（带计时与 HTTPS 检查） ----------
        var voiceBtn = document.getElementById('journal-voice-btn');
        var mediaRecorder = null;
        var audioChunks = [];
        var recordTimer = null;
        var recordSeconds = 0;

        function formatElapsed(sec) {
            return Math.floor(sec / 60) + ':' + pad2(sec % 60);
        }

        if (voiceBtn) {
            voiceBtn.addEventListener('click', async function () {
                if (mediaRecorder && mediaRecorder.state === 'recording') {
                    mediaRecorder.stop();
                    return;
                }
                var statusEl = document.getElementById('journal-input-status');
                if (global.isSecureContext === false) {
                    statusEl.textContent = '录音需要在 HTTPS 安全连接（或 localhost）下使用。';
                    return;
                }
                if (!global.navigator.mediaDevices || !global.MediaRecorder) {
                    statusEl.textContent = '当前浏览器不支持网页录音，可以直接打字记一笔。';
                    return;
                }
                try {
                    var stream = await navigator.mediaDevices.getUserMedia({ audio: true });
                    audioChunks = [];
                    var mime = '';
                    if (global.MediaRecorder.isTypeSupported('audio/webm;codecs=opus')) mime = 'audio/webm;codecs=opus';
                    else if (global.MediaRecorder.isTypeSupported('audio/mp4')) mime = 'audio/mp4';
                    mediaRecorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);

                    recordSeconds = 0;
                    recordTimer = setInterval(function () {
                        recordSeconds += 1;
                        statusEl.textContent = '录音中 ' + formatElapsed(recordSeconds) + ' · 说完点「停止并转写」';
                    }, 1000);

                    mediaRecorder.ondataavailable = function (ev) {
                        if (ev.data && ev.data.size) audioChunks.push(ev.data);
                    };
                    mediaRecorder.onstop = async function () {
                        if (recordTimer) { clearInterval(recordTimer); recordTimer = null; }
                        voiceBtn.classList.remove('is-recording');
                        voiceBtn.textContent = '🎙 说话';
                        stream.getTracks().forEach(function (t) { t.stop(); });
                        var actualMime = mediaRecorder.mimeType || mime || 'audio/webm';
                        var blob = new Blob(audioChunks, { type: actualMime });
                        if (blob.size < 100) { statusEl.textContent = '录音太短或为空。'; return; }
                        statusEl.textContent = '正在上传并转写语音（约 10～30 秒）…';
                        voiceBtn.disabled = true;
                        try {
                            var fd = new FormData();
                            var ext = actualMime.indexOf('mp4') >= 0 ? '.m4a' : '.webm';
                            fd.append('audio', blob, 'voice' + ext);
                            fd.append('kind', selectedKind());
                            var resp = await global.fetch(urls.voiceUrl, {
                                method: 'POST',
                                headers: { 'X-CSRFToken': csrfToken },
                                body: fd,
                            });
                            var data = await resp.json();
                            if (!resp.ok || !data.success) throw new Error(data.error || '语音转写失败');
                            document.getElementById('journal-date').value = serverToday;
                            statusEl.textContent = '已转写并记下 ✓';
                            loadJournal();
                        } catch (err) {
                            statusEl.textContent = err.message;
                        } finally {
                            voiceBtn.disabled = false;
                        }
                    };
                    mediaRecorder.start();
                    voiceBtn.classList.add('is-recording');
                    voiceBtn.textContent = '⏹ 停止并转写';
                    statusEl.textContent = '录音中 0:00 · 说完点「停止并转写」';
                } catch (err) {
                    statusEl.textContent = '打不开麦克风：' + err.message + '（也可以直接打字记）';
                }
            });
        }

        // ---------- 目标与提醒 ----------
        function statusLabel(s) {
            return { active: '进行中', proposed: '待确认', paused: '已暂停', done: '已完成', dropped: '已放弃' }[s] || s;
        }
        function horizonLabel(h) {
            return { quarter: '季度', month: '月度', year: '年度' }[h] || h;
        }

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
                box.appendChild(el('p', 'agent-muted', '还没有目标。可以让伴侣提提案，或在下方新建。'));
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
                    ops.appendChild(okBtn);
                    ops.appendChild(noBtn);
                } else if (g.status === 'active' || g.status === 'paused') {
                    var noteInput = document.createElement('input');
                    noteInput.type = 'text';
                    noteInput.placeholder = '补一句实际进展…';
                    noteInput.className = 'agent-input';
                    noteInput.style.cssText = 'flex:1;min-width:140px;font-size:15px;padding:7px 9px;';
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
                    ops.appendChild(noteInput);
                    ops.appendChild(noteBtn);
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
                    title: title,
                    horizon: document.getElementById('goal-horizon').value,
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
                item.appendChild(el('div', 'agent-item-meta', (r.remind_local || r.remind_at) + ' 提醒'));
                item.appendChild(el('div', 'agent-text', r.content));
                var ops = el('div', 'agent-item-ops');
                var doneBtn = el('button', 'agent-btn small', '完成');
                var cancelBtn = el('button', 'agent-btn small', '取消');
                doneBtn.addEventListener('click', function () { changeReminder(r.id, 'done'); });
                cancelBtn.addEventListener('click', function () { changeReminder(r.id, 'cancelled'); });
                ops.appendChild(doneBtn);
                ops.appendChild(cancelBtn);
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

        // ---------- 简报、推送、模型与运行审计 ----------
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
                statusEl.textContent = data.sent
                    ? '✅ 测试推送已发出'
                    : ('未发出：' + (res.error || res.reason || '请检查渠道配置'));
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
                    box.textContent = res.content + '\n\n（已同步写入伴侣对话流。）';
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
