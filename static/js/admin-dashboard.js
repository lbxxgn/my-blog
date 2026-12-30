// 记住/恢复文章管理列表的滚动位置：从详情页返回或刷新后回到原来的阅读位置
(function () {
    const key = 'adminListScroll:' + window.location.pathname + window.location.search;

    window.addEventListener('pagehide', function () {
        try {
            sessionStorage.setItem(key, JSON.stringify({ y: window.scrollY, t: Date.now() }));
        } catch (error) { /* 隐私模式下不可写，忽略 */ }
    });

    function restoreScroll() {
        let saved = null;
        try {
            saved = JSON.parse(sessionStorage.getItem(key) || 'null');
        } catch (error) {
            saved = null;
        }
        if (!saved || typeof saved.y !== 'number' || Date.now() - saved.t > 5 * 60 * 1000) return;
        sessionStorage.removeItem(key);
        if (saved.y > 0) {
            window.requestAnimationFrame(function () {
                window.scrollTo(0, saved.y);
            });
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', restoreScroll);
    } else {
        restoreScroll();
    }
})();

// 管理后台仪表盘页面脚本（由模板内联 JS 外置而来）
let selectedPosts = new Set();
let selectionScope = 'page'; // page=当前页手工选择；filter=当前筛选结果全选

// 选择集跨页保留：按筛选条件分 key 存入 sessionStorage（key 里去掉 page，翻页才能复用）
function buildSelectionKey() {
    const params = new URLSearchParams(window.location.search);
    params.delete('page');
    const query = params.toString();
    return 'adminPostSelection:' + (query || 'all');
}

const SELECTION_KEY = buildSelectionKey();

function persistSelection() {
    try {
        if (selectedPosts.size === 0) {
            sessionStorage.removeItem(SELECTION_KEY);
            return;
        }
        sessionStorage.setItem(SELECTION_KEY, JSON.stringify({
            ids: Array.from(selectedPosts),
            scope: selectionScope
        }));
    } catch (error) {
        /* 隐私模式下不可写，忽略即可 */
    }
}

function dropPersistedSelection() {
    try {
        sessionStorage.removeItem(SELECTION_KEY);
    } catch (error) { /* 忽略 */ }
}

function restoreSelection() {
    let stored = null;
    try {
        stored = JSON.parse(sessionStorage.getItem(SELECTION_KEY) || 'null');
    } catch (error) {
        stored = null;
    }
    if (!stored || !Array.isArray(stored.ids) || stored.ids.length === 0) {
        return;
    }
    selectedPosts = new Set(stored.ids.map(id => Number(id)));
    selectionScope = stored.scope === 'filter' ? 'filter' : 'page';
}

function notifyDashboard(message, type = 'success') {
    if (window.showAppToast) {
        window.showAppToast(message, type);
        return;
    }
    console[type === 'error' ? 'error' : 'log'](message);
}

function reloadAfterToast(delay = 650) {
    setTimeout(() => window.location.reload(), delay);
}

// 解析批量操作响应，保留 HTTP 状态码以区分会话过期
async function parseActionResponse(response) {
    const data = await response.json().catch(() => ({}));
    return { status: response.status, data };
}

// 失败提示兜底：401 提示登录过期并跳转，其余取 message/error，避免显示 undefined
function actionFailureMessage(result) {
    if (result.status === 401) {
        setTimeout(() => { window.location.href = '/login'; }, 800);
        return '登录已过期，请重新登录';
    }
    return '操作失败：' + (result.data.message || result.data.error || '未知错误');
}

function actionErrorMessage(error) {
    return '操作失败：' + (error && error.message ? error.message : error);
}

function getSelectedPostRows() {
    return Array.from(selectedPosts)
        .map(postId => document.querySelector(`tr[data-post-id="${postId}"]`))
        .filter(Boolean);
}

function updateRowCategory(row, categoryName) {
    const statusSpan = row?.querySelector('.status');
    if (!statusSpan) return;

    statusSpan.setAttribute('data-category', categoryName || '未分类');
}

function updateRowStatus(row, isPublished) {
    const cell = row?.children?.[2];
    if (!cell) return;

    const statusSpan = cell.querySelector('.status');
    const typeLabel = statusSpan?.getAttribute('data-type') || '文章';
    const categoryLabel = statusSpan?.getAttribute('data-category') || '未分类';

    cell.innerHTML = isPublished
        ? `<span class="status published" data-type="${typeLabel}" data-category="${categoryLabel}">已发布</span>`
        : `<span class="status draft" data-type="${typeLabel}" data-category="${categoryLabel}">草稿</span>`;
}

function removeSelectedRows() {
    getSelectedPostRows().forEach(row => row.remove());
    clearSelection();
}

document.addEventListener('DOMContentLoaded', function() {
    // Batch category form
    document.getElementById('batchCategoryForm').addEventListener('submit', function(e) {
        e.preventDefault();

        const categoryId = document.getElementById('batchCategorySelect').value;
        const postIds = Array.from(selectedPosts);

        if (postIds.length === 0) {
            notifyDashboard('请先选择文章', 'error');
            return;
        }

        // Send to backend
        const csrfToken = document.querySelector('meta[name="csrf_token"]').getAttribute('content');
        AppHttp.request('/admin/batch-update-category', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': csrfToken
            },
            body: JSON.stringify({
                post_ids: postIds,
                category_id: categoryId === '' ? null : parseInt(categoryId),
                csrf_token: csrfToken
            }),
            acceptErrors: true,
            silent: true
        })
        .then(parseActionResponse)
        .then(result => {
            const data = result.data;
            if (data.success) {
                notifyDashboard(data.message);
                const selectedOption = document.getElementById('batchCategorySelect').selectedOptions[0];
                const categoryName = categoryId === '' ? '' : (selectedOption?.textContent || '');
                getSelectedPostRows().forEach(row => updateRowCategory(row, categoryName));
                closeBatchCategoryModal();
                clearSelection();
            } else {
                notifyDashboard(actionFailureMessage(result), 'error');
            }
        })
        .catch(error => {
            notifyDashboard(actionErrorMessage(error), 'error');
        });
    });
});

function filterByType() {
    const type = document.getElementById('typeFilter').value;
    const url = new URL(window.location.href);
    if (type) {
        url.searchParams.set('type', type);
    } else {
        url.searchParams.delete('type');
    }
    url.searchParams.set('page', '1');
    window.location.href = url.toString();
}

function filterByCategory() {
    const categoryFilter = document.getElementById('categoryFilter');
    const selectedCategory = categoryFilter.value;

    // Build URL with parameters
    const url = new URL(window.location);
    if (selectedCategory === '') {
        url.searchParams.delete('category_id');
    } else {
        url.searchParams.set('category_id', selectedCategory);
    }
    url.searchParams.set('page', '1'); // Reset to first page when changing category
    url.searchParams.set('per_page', document.getElementById('perPageSelect').value);

    window.location = url.toString();
}

async function toggleSelectAll() {
    const selectAllCheckbox = document.getElementById('selectAll');
    const checkboxes = document.querySelectorAll('.post-checkbox');

    if (!selectAllCheckbox.checked) {
        checkboxes.forEach(checkbox => { checkbox.checked = false; });
        selectedPosts.clear();
        selectionScope = 'page';
        updateBatchActions();
        return;
    }

    selectAllCheckbox.disabled = true;
    try {
        // 全选范围是“当前筛选结果”，不只当前页
        const data = await AppHttp.json('/admin/post-ids' + window.location.search, {
            headers: { 'Accept': 'application/json' }
        });
        if (!data.success) {
            throw new Error(data.error || '加载筛选结果失败');
        }
        selectedPosts = new Set(data.ids.map(id => Number(id)));
        selectionScope = 'filter';
        checkboxes.forEach(checkbox => {
            checkbox.checked = selectedPosts.has(parseInt(checkbox.value));
        });
        notifyDashboard(`已选中当前筛选结果 ${selectedPosts.size} 篇`);
    } catch (error) {
        selectAllCheckbox.checked = false;
        notifyDashboard('全选失败：' + (error.message || error), 'error');
    } finally {
        selectAllCheckbox.disabled = false;
        updateBatchActions();
    }
}

function togglePostSelection(checkbox) {
    const postId = parseInt(checkbox.value);
    if (checkbox.checked) {
        selectedPosts.add(postId);
    } else {
        selectedPosts.delete(postId);
    }
    // 手工勾选后不再代表"整个筛选结果"
    selectionScope = 'page';
    updateBatchActions();
}

function changePerPage() {
    const perPage = document.getElementById('perPageSelect').value;
    const categoryFilter = document.getElementById('categoryFilter');
    const url = new URL(window.location);
    url.searchParams.set('per_page', perPage);
    url.searchParams.set('page', '1'); // Reset to first page

    // Keep category filter
    const selectedCategory = categoryFilter.value;
    if (selectedCategory !== '') {
        url.searchParams.set('category_id', selectedCategory);
    }

    window.location = url.toString();
}

function updateBatchActions() {
    const batchActionsBar = document.getElementById('batchActionsBar');
    const selectedCount = document.getElementById('selectedCount');
    const scopeLabel = document.getElementById('selectedScope');
    const selectAllCheckbox = document.getElementById('selectAll');
    const visibleCheckboxes = Array.from(document.querySelectorAll('.post-checkbox'));

    // 以集合为准同步勾选态，翻页/恢复后不会与 DOM 不一致
    visibleCheckboxes.forEach(checkbox => {
        checkbox.checked = selectedPosts.has(parseInt(checkbox.value, 10));
    });

    const visibleTotal = visibleCheckboxes.length;
    const checkedVisible = visibleCheckboxes.filter(checkbox => checkbox.checked).length;

    if (batchActionsBar) {
        // 用悬浮工具条代替在表格上方插入/移除节点，勾选时下方列表不再整体下移
        batchActionsBar.classList.toggle('is-visible', selectedPosts.size > 0);
        batchActionsBar.setAttribute('aria-hidden', selectedPosts.size > 0 ? 'false' : 'true');
    }
    if (selectedCount) {
        selectedCount.textContent = selectedPosts.size;
    }
    if (scopeLabel) {
        scopeLabel.textContent = selectionScope === 'filter' ? '（当前筛选结果全部）' : '';
    }
    if (selectAllCheckbox) {
        // 全选框只表示"本页是否全选"，不能因为别处选中了 1 篇就显示为勾选
        selectAllCheckbox.checked = visibleTotal > 0 && checkedVisible === visibleTotal;
        selectAllCheckbox.indeterminate = checkedVisible > 0 && checkedVisible < visibleTotal;
    }

    persistSelection();
}

function clearSelection() {
    const checkboxes = document.querySelectorAll('.post-checkbox');
    checkboxes.forEach(checkbox => {
        checkbox.checked = false;
    });

    const selectAllCheckbox = document.getElementById('selectAll');
    if (selectAllCheckbox) {
        selectAllCheckbox.checked = false;
        selectAllCheckbox.indeterminate = false;
    }
    selectedPosts.clear();
    selectionScope = 'page';
    dropPersistedSelection();
    updateBatchActions();
}

function showBatchCategoryModal() {
    if (selectedPosts.size === 0) {
        notifyDashboard('请先选择文章', 'error');
        return;
    }

    document.getElementById('batchCategoryModal').style.display = 'flex';
}

function closeBatchCategoryModal() {
    document.getElementById('batchCategoryModal').style.display = 'none';
}

function showBatchDeleteModal() {
    if (selectedPosts.size === 0) {
        notifyDashboard('请先选择文章', 'error');
        return;
    }

    document.getElementById('deleteCount').textContent = selectedPosts.size;
    document.getElementById('batchDeleteModal').style.display = 'flex';
}

function closeBatchDeleteModal() {
    document.getElementById('batchDeleteModal').style.display = 'none';
}

function confirmBatchDelete() {
    const postIds = Array.from(selectedPosts);

    if (postIds.length === 0) {
        notifyDashboard('请先选择文章', 'error');
        return;
    }

    // Send to backend
    const csrfToken = document.querySelector('meta[name="csrf_token"]').getAttribute('content');
    AppHttp.request('/admin/batch-delete', {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': csrfToken
        },
        body: JSON.stringify({
            post_ids: postIds
        }),
        acceptErrors: true,
        silent: true
    })
    .then(parseActionResponse)
    .then(result => {
        const data = result.data;
        if (data.success) {
            closeBatchDeleteModal();
            notifyDashboard(data.message);
            // 文章已移出列表，清空选择记录再刷新，避免恢复出已删除的 id
            dropPersistedSelection();
            selectedPosts.clear();
            reloadAfterToast();
        } else {
            notifyDashboard(actionFailureMessage(result), 'error');
        }
    })
    .catch(error => {
        notifyDashboard(actionErrorMessage(error), 'error');
    });
}

// Batch publish/unpublish functions
async function showBatchPublishModal() {
    if (selectedPosts.size === 0) {
        notifyDashboard('请先选择文章', 'error');
        return;
    }

    const confirmed = await window.showAppConfirm(`确定要发布 ${selectedPosts.size} 篇文章吗？`);
    if (confirmed) {
        performBatchPublish(true);
    }
}

async function showBatchUnpublishModal() {
    if (selectedPosts.size === 0) {
        notifyDashboard('请先选择文章', 'error');
        return;
    }

    const confirmed = await window.showAppConfirm(`确定要取消发布 ${selectedPosts.size} 篇文章吗？`);
    if (confirmed) {
        performBatchPublish(false);
    }
}

function performBatchPublish(publish) {
    const postIds = Array.from(selectedPosts);

    const csrfToken = document.querySelector('meta[name="csrf_token"]').getAttribute('content');
    AppHttp.request('/admin/batch-publish', {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': csrfToken
        },
        body: JSON.stringify({
            post_ids: postIds,
            publish: publish
        }),
        acceptErrors: true,
        silent: true
    })
    .then(parseActionResponse)
    .then(result => {
        const data = result.data;
        if (data.success) {
            notifyDashboard(data.message);
            getSelectedPostRows().forEach(row => updateRowStatus(row, publish));
            clearSelection();
        } else {
            notifyDashboard(actionFailureMessage(result), 'error');
        }
    })
    .catch(error => {
        notifyDashboard(actionErrorMessage(error), 'error');
    });
}

// Single post quick publish
async function publishSinglePost(postId, button) {
    if (!postId) return;

    const confirmed = window.showAppConfirm
        ? await window.showAppConfirm('确定要发布这篇文章吗？')
        : true;
    if (!confirmed) return;

    const originalText = button ? button.textContent : '';
    if (button) {
        button.disabled = true;
        button.textContent = '发布中...';
    }

    const csrfToken = document.querySelector('meta[name="csrf_token"]').getAttribute('content');
    AppHttp.request('/admin/batch-publish', {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': csrfToken
        },
        body: JSON.stringify({
            post_ids: [postId],
            publish: true
        }),
        acceptErrors: true,
        silent: true
    })
    .then(parseActionResponse)
    .then(result => {
        const data = result.data;
        if (data.success) {
            notifyDashboard(data.message);
            const row = document.querySelector(`tr[data-post-id="${postId}"]`);
            if (row) updateRowStatus(row, true);
            if (button) button.remove();
        } else {
            notifyDashboard(actionFailureMessage(result), 'error');
            if (button) {
                button.disabled = false;
                button.textContent = originalText;
            }
        }
    })
    .catch(error => {
        notifyDashboard(actionErrorMessage(error), 'error');
        if (button) {
            button.disabled = false;
            button.textContent = originalText;
        }
    });
}

// Batch tags functions
function showBatchTagsModal() {
    if (selectedPosts.size === 0) {
        notifyDashboard('请先选择文章', 'error');
        return;
    }

    document.getElementById('batchTagsModal').style.display = 'flex';
}

function closeBatchTagsModal() {
    document.getElementById('batchTagsModal').style.display = 'none';
}

// Batch access functions
function showBatchAccessModal() {
    if (selectedPosts.size === 0) {
        notifyDashboard('请先选择文章', 'error');
        return;
    }

    document.getElementById('batchAccessModal').style.display = 'flex';
}

function closeBatchAccessModal() {
    document.getElementById('batchAccessModal').style.display = 'none';
}

function togglePasswordField() {
    const accessLevel = document.getElementById('batchAccessLevel').value;
    const passwordField = document.getElementById('passwordFieldGroup');

    if (accessLevel === 'password') {
        passwordField.style.display = 'block';
    } else {
        passwordField.style.display = 'none';
    }
}

// Add event listeners for new forms
document.addEventListener('DOMContentLoaded', function() {
    restoreSelection();
    updateBatchActions();

    // Batch tags form
    const batchTagsForm = document.getElementById('batchTagsForm');
    if (batchTagsForm) {
        batchTagsForm.addEventListener('submit', function(e) {
            e.preventDefault();

            const tagsInput = document.getElementById('batchTagsInput').value;
            const tags = tagsInput.split(',').map(t => t.trim()).filter(t => t);
            const postIds = Array.from(selectedPosts);

            if (postIds.length === 0) {
                notifyDashboard('请先选择文章', 'error');
                return;
            }

            if (tags.length === 0) {
                notifyDashboard('请输入至少一个标签', 'error');
                return;
            }

            const csrfToken = document.querySelector('meta[name="csrf_token"]').getAttribute('content');
            AppHttp.request('/admin/batch-add-tags', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': csrfToken
                },
                body: JSON.stringify({
                    post_ids: postIds,
                    tags: tags
                }),
                acceptErrors: true,
                silent: true
            })
            .then(parseActionResponse)
            .then(result => {
                const data = result.data;
                if (data.success) {
                    notifyDashboard(data.message);
                    closeBatchTagsModal();
                    document.getElementById('batchTagsInput').value = '';
                    clearSelection();
                } else {
                    notifyDashboard(actionFailureMessage(result), 'error');
                }
            })
            .catch(error => {
                notifyDashboard(actionErrorMessage(error), 'error');
            });
        });
    }

    // Batch access form
    const batchAccessForm = document.getElementById('batchAccessForm');
    if (batchAccessForm) {
        batchAccessForm.addEventListener('submit', function(e) {
            e.preventDefault();

            const accessLevel = document.getElementById('batchAccessLevel').value;
            const accessPassword = document.getElementById('batchAccessPassword').value;
            const postIds = Array.from(selectedPosts);

            if (postIds.length === 0) {
                notifyDashboard('请先选择文章', 'error');
                return;
            }

            if (accessLevel === 'password' && !accessPassword) {
                notifyDashboard('请输入访问密码', 'error');
                return;
            }

            const csrfToken = document.querySelector('meta[name="csrf_token"]').getAttribute('content');
            AppHttp.request('/admin/batch-update-access', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': csrfToken
                },
                body: JSON.stringify({
                    post_ids: postIds,
                    access_level: accessLevel,
                    access_password: accessPassword
                }),
                acceptErrors: true,
                silent: true
            })
            .then(parseActionResponse)
            .then(result => {
                const data = result.data;
                if (data.success) {
                    notifyDashboard(data.message);
                    closeBatchAccessModal();
                    document.getElementById('batchAccessPassword').value = '';
                    clearSelection();
                } else {
                    notifyDashboard(actionFailureMessage(result), 'error');
                }
            })
            .catch(error => {
                notifyDashboard(actionErrorMessage(error), 'error');
            });
        });
    }
});

// ---------------------------------------------------------------------------
// 模板里的 onclick / onchange 统一改成 data-action，这里集中分发。
// （原来 26 处内联事件处理器，是收紧 CSP script-src 的主要障碍）
// ---------------------------------------------------------------------------

const dashboardClickActions = {
    'batch-publish': function () { showBatchPublishModal(); },
    'batch-unpublish': function () { showBatchUnpublishModal(); },
    'batch-category': function () { showBatchCategoryModal(); },
    'batch-tags': function () { showBatchTagsModal(); },
    'batch-access': function () { showBatchAccessModal(); },
    'batch-delete': function () { showBatchDeleteModal(); },
    'clear-selection': function () { clearSelection(); },
    'publish-single': function (btn) { publishSinglePost(Number(btn.dataset.postId), btn); },
    'close-batch-category': function () { closeBatchCategoryModal(); },
    'close-batch-delete': function () { closeBatchDeleteModal(); },
    'confirm-batch-delete': function () { confirmBatchDelete(); },
    'close-batch-tags': function () { closeBatchTagsModal(); },
    'close-batch-access': function () { closeBatchAccessModal(); }
};

const dashboardChangeActions = {
    'toggle-select-all': function () { toggleSelectAll(); },
    'toggle-post-selection': function (el) { togglePostSelection(el); },
    'toggle-password-field': function () { togglePasswordField(); }
};

document.addEventListener('click', function (event) {
    const btn = event.target.closest('[data-action]');
    if (!btn) return;
    const handler = dashboardClickActions[btn.dataset.action];
    if (handler) handler(btn);
});

document.addEventListener('change', function (event) {
    const el = event.target;

    if (el.matches('[data-auto-submit]') && el.form) {
        el.form.submit();
        return;
    }

    const action = el.dataset.changeAction;
    if (!action) return;
    const handler = dashboardChangeActions[action];
    if (handler) handler(el);
});
