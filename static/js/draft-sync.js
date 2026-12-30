/**
 * 编辑器自动保存与恢复管理器（内部防丢稿机制）。
 *
 * 注意：
 * - 这里的“自动保存/暂存”不等于业务草稿；业务草稿是 posts.is_published=0 的记录。
 * - 已有 postId：把未提交的表单快照同步到服务端快照层（/api/drafts），绝不直接改线上正文；
 *   打开编辑器时若发现较新的未提交快照，弹出恢复横幅，点击「恢复」只回填编辑器表单，不写库。
 * - 新建内容（尚无 postId）：不写服务端快照（避免同一设备多个新建页互相覆盖），
 *   改存 sessionStorage（按标签页天然隔离，同一标签页刷新不丢，关掉标签页自动清理）。
 */
class DraftSyncManager {
    constructor() {
        this.autoSaveInterval = 15000;
        this.maxSaveInterval = 60000;
        this.autoSaveTimer = null;
        this.currentDraftId = null;
        this.lastSyncTime = null;
        this.deviceInfo = this.getDeviceInfo();
        this.postId = null;
        this.pendingRecoveryDraft = null;
        this.dirty = false;
        this.deviceToken = this.getDeviceToken();
        this.postUpdatedAt = null;
    }

    init(postId = null) {
        this.postId = postId || null;
        this.postUpdatedAt = document.getElementById('editorForm')?.dataset.postUpdated || null;
        this.loadLastSyncTime();
        this.observeContentChanges();
        this.checkForExistingDrafts();
        this.emitStatus('idle', '未修改');
        window.addEventListener('beforeunload', (e) => {
            if (this.dirty) {
                e.preventDefault();
                e.returnValue = '';
            }
        });
    }

    observeContentChanges() {
        const titleInput = document.getElementById('title');
        const contentTextarea = document.getElementById('content');
        const categoryInput = document.getElementById('category_id');
        const tagsInput = document.getElementById('tags');
        const accessInput = document.getElementById('access_level');
        const debouncedSave = this.debounceMax(() => { this.saveDraft(); }, this.autoSaveInterval, this.maxSaveInterval);
        const markDirty = () => {
            this.dirty = true;
            this.emitStatus('dirty', '有未保存修改');
        };
        [titleInput, contentTextarea, tagsInput].forEach(el => {
            el?.addEventListener('input', markDirty);
            el?.addEventListener('input', debouncedSave);
        });
        [categoryInput, accessInput].forEach(el => {
            el?.addEventListener('change', markDirty);
            el?.addEventListener('change', debouncedSave);
        });
        window.addEventListener('editor:content-change', markDirty);
        window.addEventListener('editor:content-change', debouncedSave);
        window.addEventListener('editor:images-updated', () => {
            this.emitStatus('dirty', '图片已更新，等待保存');
        });
    }

    async saveDraft() {
        const saveStatus = document.getElementById('saveStatus');
        const formData = this.getFormData();
        if (!this.isMeaningfulDraft(formData)) {
            return;
        }

        // 新建未落库内容：只做标签页内本地暂存，不请求服务端快照接口
        if (!this.postId) {
            const localTime = this.saveToLocalStorage(formData);
            if (saveStatus) {
                saveStatus.textContent = `已自动暂存到本标签页 ${this.getTimeAgo(localTime)}`;
                saveStatus.className = 'save-status saved';
            }
            this.dirty = false;
            this.emitStatus('saved', `已自动暂存到本标签页 ${this.getTimeAgo(localTime)}`, { localTime });
            return;
        }

        if (saveStatus) {
            saveStatus.textContent = '正在自动备份...';
            saveStatus.className = 'save-status saving';
        }
        this.emitStatus('saving', '正在自动备份...');
        try {
            const result = await AppHttp.postJSON('/api/drafts', {
                post_id: this.postId,
                device_info: this.deviceInfo,
                device_token: this.deviceToken,
                ...formData,
            }, { silent: true });
            if (result.success) {
                this.currentDraftId = result.draft_id;
                this.lastSyncTime = result.updated_at;
                if (result.status === 'conflict_detected' && result.other_drafts?.length > 0) {
                    this.showConflictDialog(result.other_drafts);
                } else if (saveStatus) {
                    saveStatus.textContent = `已自动保存修改 ${this.getTimeAgo(result.updated_at)}`;
                    saveStatus.className = 'save-status saved';
                }
                this.saveToLocalStorage(formData);
                localStorage.setItem(`last_sync_${this.postId}`, result.updated_at);
                this.dirty = false;
                this.emitStatus('saved', `已自动保存修改 ${this.getTimeAgo(result.updated_at)}`, {
                    serverTime: result.updated_at,
                    localTime: new Date().toISOString(),
                });
            } else {
                throw new Error(result.error || '自动备份失败');
            }
        } catch (error) {
            console.error('自动备份失败:', error);
            if (saveStatus) {
                saveStatus.textContent = '网络暂不可用，已备份到本机';
                saveStatus.className = 'save-status error';
            }
            const localTime = this.saveToLocalStorage(this.getFormData());
            this.emitStatus('offline', '服务器暂不可用，已备份到本机浏览器', { localTime });
        }
    }

    async checkForExistingDrafts() {
        const localDraft = this.getFromLocalStorage();
        let serverDrafts = [];
        if (this.postId) {
            try {
                const result = await AppHttp.json(`/api/drafts?post_id=${this.postId}`, { silent: true });
                if (result.success && result.drafts?.length > 0) {
                    serverDrafts = result.drafts;
                }
            } catch (error) {
                console.error('查询自动保存快照失败:', error);
            }
        }
        const candidate = this.pickRecoveryCandidate(serverDrafts, localDraft);
        if (!candidate || this.isRecoveryDismissed(candidate)) {
            return;
        }
        this.pendingRecoveryDraft = candidate;
        this.showDraftRecoveryBanner(candidate);
    }

    pickRecoveryCandidate(serverDrafts, localDraft) {
        const candidates = [];
        const currentSnapshot = this.getComparableSnapshot(this.getFormData());
        if (Array.isArray(serverDrafts)) {
            serverDrafts.forEach(draft => {
                const candidate = {
                    ...draft,
                    source: 'server',
                    label: draft.device_info ? `未提交修改（${draft.device_info}）` : '未提交修改（其他设备/标签页）',
                    timestamp: draft.updated_at,
                };
                if (this.isMeaningfulDraft(candidate) && !this.isSameAsCurrent(candidate, currentSnapshot)) {
                    candidates.push(candidate);
                }
            });
        }
        if (localDraft) {
            const candidate = {
                ...localDraft,
                source: 'local',
                label: this.postId ? '本机未提交的修改' : '本标签页未提交的修改',
                timestamp: localDraft.saved_at,
            };
            if (this.isMeaningfulDraft(candidate) && !this.isSameAsCurrent(candidate, currentSnapshot)) {
                candidates.push(candidate);
            }
        }
        if (this.postUpdatedAt) {
            const raw = String(this.postUpdatedAt);
            const base = new Date(/Z$|[+-]\d{2}:?\d{2}$/.test(raw) ? raw : raw.replace(' ', 'T') + 'Z');
            if (!isNaN(base.getTime())) {
                const newer = candidates.filter(c => new Date(c.timestamp || 0) > base);
                if (newer.length) candidates = newer;
            }
        }
        candidates.sort((a, b) => new Date(b.timestamp || 0) - new Date(a.timestamp || 0));
        return candidates[0] || null;
    }

    showDraftRecoveryBanner(candidate) {
        const banner = document.getElementById('draftRecovery');
        if (!banner) return;
        const text = banner.querySelector('.recovery-text');
        if (text) {
            text.textContent = `发现${candidate.label}（${this.getTimeAgo(candidate.timestamp)}）：${this.previewText(candidate.content, 80) || candidate.title || '无标题'}`;
        }
        banner.style.display = 'block';
        banner.classList.remove('u-hidden');
    }

    hideDraftRecoveryBanner() {
        const banner = document.getElementById('draftRecovery');
        if (banner) {
            banner.style.display = 'none';
            banner.classList.add('u-hidden');
        }
    }

    showConflictDialog(otherDrafts) {
        document.querySelectorAll('.draft-conflict-modal').forEach(el => el.remove());
        const modal = document.createElement('div');
        modal.className = 'draft-conflict-modal';
        const currentData = this.getFormData();
        const other = otherDrafts[0];
        modal.innerHTML = `<div class="modal-content"><div class="modal-header"><h2>另一台设备有未提交的修改</h2></div><div class="modal-body"><p class="modal-hint">这些修改尚未保存到文章正文，选择只会填入当前编辑框，确认后仍需点击「保存」。</p><div class="conflict-version"><h3>📱 ${other.device_info || '另一台设备'} · ${this.getTimeAgo(other.updated_at)}</h3><div class="draft-preview"><strong>${this.previewText(other.title, 80)}</strong><p>${this.previewText(other.content)}</p></div><button class="btn btn-primary" data-action="keep-other">载入对方修改到编辑框</button></div><hr><div class="conflict-version current"><h3>💻 当前编辑框 · 刚刚</h3><div class="draft-preview"><strong>${this.previewText(currentData.title, 80)}</strong><p>${this.previewText(currentData.content)}</p></div><button class="btn btn-primary" data-action="keep-current">保留我当前编辑的内容</button></div><hr><button class="btn btn-secondary" data-action="merge">合并两份修改到编辑框</button></div></div>`;
        modal.querySelectorAll('[data-action]').forEach(btn => {
            btn.addEventListener('click', async () => {
                await this.resolveConflict(other.id, btn.dataset.action, other);
                modal.remove();
            });
        });
        document.body.appendChild(modal);
    }

    async resolveConflict(otherDraftId, action, otherDraft) {
        const current = this.getFormData();
        const other = otherDraft || {};
        if (action === 'keep-current') {
            this.showNotification('已保留当前编辑框内容（尚未写入正文，可点击保存）', 'info');
            return;
        }
        if (action === 'merge') {
            const divider = '\n<hr><h2>另一台设备的未提交修改</h2>\n';
            this.applyDraftData({
                ...other,
                title: current.title || other.title || '',
                content: (current.content || '') + divider + (other.content || ''),
            });
            this.showNotification('已合并到编辑框，请确认后点击「保存」生效', 'success');
            return;
        }
        // keep_other：只填回编辑器，不写 posts 表
        let target = other;
        try {
            if (otherDraftId) {
                target = await this.loadServerDraft(otherDraftId);
            }
        } catch (e) {
            target = other;
        }
        this.applyDraftData(target);
        this.showNotification('已载入另一台设备的修改到编辑框，请确认后点击「保存」', 'success');
    }

    getDeviceToken() {
        try {
            let token = sessionStorage.getItem('draft_device_token');
            if (!token) {
                token = (window.crypto && crypto.randomUUID) ? crypto.randomUUID() : ('tab-' + Date.now() + '-' + Math.random().toString(36).slice(2));
                sessionStorage.setItem('draft_device_token', token);
            }
            return token;
        } catch (e) {
            return 'tab-' + Date.now();
        }
    }

    previewText(html, limit = 180) {
        const text = String(html || '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
        return text.length > limit ? text.slice(0, limit) + '...' : text;
    }

    getDeviceInfo() {
        const ua = navigator.userAgent;
        let browser = 'Browser';
        let os = 'OS';
        if (ua.includes('Chrome')) browser = 'Chrome';
        else if (ua.includes('Firefox')) browser = 'Firefox';
        else if (ua.includes('Safari')) browser = 'Safari';
        if (ua.includes('Windows')) os = 'Windows';
        else if (ua.includes('Mac')) os = 'macOS';
        else if (ua.includes('Linux')) os = 'Linux';
        else if (ua.includes('Android')) os = 'Android';
        return `${browser} on ${os}`;
    }

    debounce(func, wait) {
        let timeout;
        return function (...args) {
            clearTimeout(timeout);
            timeout = setTimeout(() => func(...args), wait);
        };
    }

    debounceMax(func, wait, maxWait) {
        let timeout = null, maxTimeout = null, lastArgs = null;
        const flush = () => {
            clearTimeout(timeout);
            clearTimeout(maxTimeout);
            timeout = null;
            maxTimeout = null;
            func(...lastArgs);
        };
        return function (...args) {
            lastArgs = args;
            clearTimeout(timeout);
            timeout = setTimeout(flush, wait);
            if (!maxTimeout) maxTimeout = setTimeout(flush, maxWait);
        };
    }

    getTimeAgo(timestamp) {
        const now = new Date();
        const past = new Date(String(timestamp).includes('T') ? timestamp : String(timestamp).replace(' ', 'T') + 'Z');
        const diff = Math.max(0, Math.floor((now - past) / 1000));
        if (diff < 60) return '刚刚';
        if (diff < 3600) return `${Math.floor(diff / 60)}分钟前`;
        if (diff < 86400) return `${Math.floor(diff / 3600)}小时前`;
        return `${Math.floor(diff / 86400)}天前`;
    }

    getFormData() {
        return {
            title: document.getElementById('title')?.value || '',
            content: document.getElementById('content')?.value || '',
            content_format: document.getElementById('contentFormat')?.value || 'html',
            category_id: document.getElementById('category_id')?.value || null,
            tags: this.getTags(),
            access_level: document.getElementById('access_level')?.value || 'public',
        };
    }

    getTags() {
        const tagInput = document.getElementById('tags');
        return tagInput ? Array.from(new Set(tagInput.value.split(/[,，]/).map(t => t.trim()).filter(Boolean))) : [];
    }

    getCsrfToken() {
        return document.querySelector('meta[name="csrf_token"]')?.getAttribute('content');
    }

    async loadServerDraft(draftId) {
        const result = await AppHttp.json(`/api/drafts/${draftId}`, { silent: true });
        if (!result.success || !result.draft) throw new Error(result.error || '快照不存在');
        return result.draft;
    }

    applyDraftData(draft) {
        if (!draft) return;
        const titleInput = document.getElementById('title');
        const contentTextarea = document.getElementById('content');
        const categorySelect = document.getElementById('category_id');
        const tagsInput = document.getElementById('tags');
        const accessInput = document.getElementById('access_level');
        const saveStatus = document.getElementById('saveStatus');
        if (titleInput) titleInput.value = draft.title || '';
        if (typeof window.applyEditorDraft === 'function') {
            window.applyEditorDraft(draft.content || '', draft.content_format);
        } else {
            if (contentTextarea) contentTextarea.value = draft.content || '';
            if (window.quill) {
                if (window.setQuillHtml) window.setQuillHtml(draft.content || '');
                else window.quill.root.innerHTML = draft.content || '';
            }
        }
        if (categorySelect) categorySelect.value = draft.category_id != null ? String(draft.category_id) : '';
        if (tagsInput) tagsInput.value = (Array.isArray(draft.tags) ? draft.tags : []).join(', ');
        if (accessInput && draft.access_level) accessInput.value = draft.access_level;
        if (saveStatus) {
            saveStatus.textContent = '已恢复到编辑框（未保存）';
            saveStatus.className = 'save-status saved';
        }
        this.dirty = true;
        this.emitStatus('recovered', '已恢复到编辑框，确认后请点击保存');
        window.dispatchEvent(new CustomEvent('editor:images-updated'));
        window.dispatchEvent(new CustomEvent('editor:content-change'));
        this.hideDraftRecoveryBanner();
    }

    saveToLocalStorage(data) {
        const savedAt = new Date().toISOString();
        try {
            if (this.postId) {
                localStorage.setItem(`draft_${this.postId}`, JSON.stringify({ ...data, saved_at: savedAt }));
            } else {
                sessionStorage.setItem('autosave_new_form', JSON.stringify({ ...data, saved_at: savedAt }));
            }
        } catch (e) {
            console.warn('本地暂存失败:', e);
        }
        return savedAt;
    }

    getFromLocalStorage() {
        try {
            const raw = this.postId
                ? localStorage.getItem(`draft_${this.postId}`)
                : sessionStorage.getItem('autosave_new_form');
            return raw ? JSON.parse(raw) : null;
        } catch (e) {
            return null;
        }
    }

    isMeaningfulDraft(draft) {
        if (!draft) return false;
        const title = (draft.title || '').trim();
        const content = (draft.content || '').replace(/<[^>]+>/g, ' ').trim();
        return Boolean(title || content);
    }

    getComparableSnapshot(draft) {
        const tags = Array.isArray(draft.tags) ? draft.tags : [];
        return JSON.stringify({
            title: (draft.title || '').trim(),
            content: (draft.content || '').replace(/\s+/g, ' ').trim(),
            category_id: draft.category_id || null,
            tags: tags.map(tag => String(tag).trim()).filter(Boolean).sort(),
            access_level: draft.access_level || 'public',
        });
    }

    isSameAsCurrent(draft, currentSnapshot) {
        return this.getComparableSnapshot(draft) === currentSnapshot;
    }

    getRecoveryDismissKey(candidate) {
        return `autosave_recovery_dismissed_${this.postId || 'new'}_${candidate.source}_${candidate.id || 'local'}_${candidate.timestamp || 'unknown'}`;
    }

    isRecoveryDismissed(candidate) {
        return Boolean(sessionStorage.getItem(this.getRecoveryDismissKey(candidate)));
    }

    dismissRecoveryCandidate(candidate) {
        sessionStorage.setItem(this.getRecoveryDismissKey(candidate), '1');
        this.hideDraftRecoveryBanner();
    }

    async recoverPendingDraft() {
        const candidate = this.pendingRecoveryDraft;
        if (!candidate) return;
        try {
            if (candidate.source === 'server' && candidate.id) {
                const draft = await this.loadServerDraft(candidate.id);
                this.applyDraftData(draft);
            } else {
                this.applyDraftData(candidate);
            }
            this.showNotification('已恢复到编辑框，点击「保存」后正式生效', 'success');
        } catch (error) {
            this.showNotification('恢复失败: ' + error.message, 'error');
        }
    }

    discardPendingDraft() {
        const candidate = this.pendingRecoveryDraft;
        if (!candidate) return;
        this.dismissRecoveryCandidate(candidate);
        this.pendingRecoveryDraft = null;
        this.showNotification('已忽略这份未提交的修改备份', 'info');
    }

    clearDraftCache() {
        try {
            if (this.postId) {
                localStorage.removeItem(`draft_${this.postId}`);
                localStorage.removeItem(`last_sync_${this.postId}`);
            }
            sessionStorage.removeItem('autosave_new_form');
        } catch (e) { /* ignore */ }
        this.pendingRecoveryDraft = null;
        this.dirty = false;
        this.hideDraftRecoveryBanner();
        this.emitStatus('idle', '未修改');
    }

    cleanupServerDraft() {
        if (!this.currentDraftId) return;
        AppHttp.request(`/api/drafts/${this.currentDraftId}`, { method: 'DELETE', keepalive: true, silent: true }).catch(() => {});
    }

    loadLastSyncTime() {
        const key = `last_sync_${this.postId || 'new'}`;
        const time = localStorage.getItem(key);
        if (time) this.lastSyncTime = time;
    }

    showNotification(message, type = 'info') {
        if (typeof window.showAppToast === 'function') window.showAppToast(message, type);
        else if (typeof showNotification === 'function') showNotification(message, type);
        else console.log(`[${type}] ${message}`);
    }

    emitStatus(status, message, meta = {}) {
        window.dispatchEvent(new CustomEvent('draftsync:status', {
            detail: {
                status,
                message,
                postId: this.postId,
                serverTime: meta.serverTime || this.lastSyncTime || null,
                localTime: meta.localTime || this.getFromLocalStorage()?.saved_at || null,
            },
        }));
    }
}

document.addEventListener('DOMContentLoaded', () => {
    const pageType = document.body.dataset.page;
    if (pageType === 'editor' || pageType === 'admin') {
        const postIdElement = document.querySelector('[data-post-id]');
        const postId = postIdElement?.dataset.postId ? parseInt(postIdElement.dataset.postId, 10) : null;
        window.draftSync = new DraftSyncManager();
        window.draftSync.init(postId);
        window.recoverDraft = () => window.draftSync?.recoverPendingDraft();
        window.discardDraft = () => window.draftSync?.discardPendingDraft();
    }
});
