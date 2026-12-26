/**
 * AI 供应商列表页（原 templates/admin/ai_catalog.html 内联脚本）
 *
 * 供应商数据通过 <script type="application/json" id="ai-catalog-data"> 传入，
 * 操作按钮统一用 data-action + 事件委托，模板里不再有 onclick。
 */
(function () {
    'use strict';

    var catalog = [];
    var editingProviderPk = null;

    var esc = function () { return ''; };
    var api = null;
    var showMessage = null;
    var closeDialog = null;
    var clearDialogError = null;
    var showDialogError = null;

    function bindCommon() {
        esc = AiCatalog.esc;
        api = AiCatalog.api;
        showMessage = AiCatalog.showMessage;
        closeDialog = AiCatalog.closeDialog;
        clearDialogError = AiCatalog.clearDialogError;
        showDialogError = AiCatalog.showDialogError;
    }

    function renderProviders() {
        var tbody = document.getElementById('providerRows');
        if (!tbody) return;

        if (!catalog.length) {
            tbody.innerHTML = '<tr><td colspan="8" class="empty-row">暂无供应商，请先新增</td></tr>';
            return;
        }

        tbody.innerHTML = catalog.map(function (provider) {
            var modelCount = (provider.model_details || []).length;
            var detailUrl = AiCatalog.PROVIDERS_URL + '/' + provider.provider_pk;
            return '' +
                '<tr>' +
                    '<td>' +
                        '<div class="name-cell">' +
                            '<a href="' + esc(detailUrl) + '" class="catalog-name-link">' + esc(provider.name) + '</a>' +
                            '<span class="model-id">' + esc(provider.slug) + '</span>' +
                        '</div>' +
                    '</td>' +
                    '<td>' + esc(provider.driver) + '</td>' +
                    '<td><span class="model-id">' + esc(provider.base_url || '—') + '</span></td>' +
                    '<td>' + (provider.has_api_key ? '<span class="badge badge-on">已配置</span>' : '<span class="badge badge-off">未配置</span>') + '</td>' +
                    '<td>' + esc(provider.currency) + '</td>' +
                    '<td>' + modelCount + '</td>' +
                    '<td>' +
                        '<div class="badge-stack">' +
                            '<span class="badge ' + (provider.enabled ? 'badge-on' : 'badge-off') + '">' +
                                (provider.enabled ? '启用' : '停用') +
                            '</span>' +
                            (provider.is_builtin ? '<span class="badge badge-builtin">内置</span>' : '') +
                            '<span class="badge">' + esc(provider.usage_count) + ' 用户</span>' +
                        '</div>' +
                    '</td>' +
                    '<td>' +
                        '<div class="actions">' +
                            '<a href="' + esc(detailUrl) + '" class="btn">进入配置</a>' +
                            '<button type="button" class="btn" data-action="edit-provider" ' +
                                'data-provider-pk="' + esc(provider.provider_pk) + '">编辑</button>' +
                            (provider.is_builtin ? '' :
                                '<button type="button" class="btn btn-danger" data-action="remove-provider" ' +
                                'data-provider-pk="' + esc(provider.provider_pk) + '">删除</button>') +
                        '</div>' +
                    '</td>' +
                '</tr>';
        }).join('');
    }

    function openProviderDialog(pk) {
        var form = document.getElementById('providerForm');
        if (!form) return;
        form.reset();
        clearDialogError('providerDialogError');

        editingProviderPk = (pk === undefined || pk === null || pk === '') ? null : pk;
        var editing = editingProviderPk !== null;
        var provider = editing
            ? catalog.find(function (item) { return String(item.provider_pk) === String(editingProviderPk); })
            : null;
        if (editing && !provider) {
            showMessage('供应商不存在，请刷新后重试', 'error');
            return;
        }

        document.getElementById('providerDialogTitle').textContent = editing
            ? '编辑供应商：' + provider.name : '新增供应商';
        document.getElementById('providerSubmitBtn').textContent = editing
            ? '保存供应商' : '创建供应商';

        var slugInput = document.getElementById('providerSlug');
        var driverSelect = document.getElementById('providerDriver');
        slugInput.readOnly = editing;
        driverSelect.disabled = editing;

        if (editing) {
            slugInput.value = provider.slug;
            document.getElementById('providerName').value = provider.name || '';
            document.getElementById('providerDriver').value = provider.driver || 'openai_compatible';
            document.getElementById('providerCurrency').value = provider.currency || 'CNY';
            document.getElementById('providerBaseUrl').value = provider.base_url || '';
            document.getElementById('providerSort').value = provider.sort_order === undefined ? 50 : provider.sort_order;
            document.getElementById('providerEnabled').checked = !!provider.enabled;
            document.getElementById('providerAllowCustom').checked = !!provider.allow_custom_model;
            document.getElementById('providerRequiresBaseUrl').checked = !!provider.requires_base_url;
            document.getElementById('providerDescription').value = provider.description || '';
        } else {
            document.getElementById('providerCurrency').value = 'CNY';
            document.getElementById('providerSort').value = '50';
            document.getElementById('providerEnabled').checked = true;
            driverSelect.value = 'openai_compatible';
            Array.from(driverSelect.options).forEach(function (option) {
                option.disabled = option.value !== 'openai_compatible';
            });
        }

        document.getElementById('providerApiKey').value = '';
        document.getElementById('providerApiKeyHint').textContent = editing
            ? (provider.has_api_key
                ? '当前已保存密钥：' + (provider.api_key_masked || '已配置') + '。留空则不修改，输入新密钥则覆盖。'
                : '尚未配置密钥。填入后该供应商下的所有模型共用此密钥，密钥会加密存储。')
            : '一个供应商只需配置一份密钥，该供应商下的模型共用；密钥会加密存储，也可稍后在编辑中补充。';
        var clearWrap = document.getElementById('providerClearKeyWrap');
        var clearBox = document.getElementById('providerClearApiKey');
        clearBox.checked = false;
        clearWrap.hidden = !(editing && provider.has_api_key);

        document.getElementById('providerDialog').showModal();
    }

    async function submitProvider(event) {
        event.preventDefault();
        var button = document.getElementById('providerSubmitBtn');

        var payload = {
            name: document.getElementById('providerName').value.trim(),
            driver: document.getElementById('providerDriver').value,
            description: document.getElementById('providerDescription').value.trim(),
            base_url: document.getElementById('providerBaseUrl').value.trim(),
            currency: document.getElementById('providerCurrency').value.trim(),
            sort_order: document.getElementById('providerSort').value,
            enabled: document.getElementById('providerEnabled').checked,
            allow_custom_model: document.getElementById('providerAllowCustom').checked,
            requires_base_url: document.getElementById('providerRequiresBaseUrl').checked
        };
        var apiKey = document.getElementById('providerApiKey').value.trim();
        if (apiKey) payload.api_key = apiKey;
        if (document.getElementById('providerClearApiKey').checked) {
            payload.clear_api_key = true;
        }

        button.disabled = true;
        try {
            if (editingProviderPk !== null) {
                await api(AiCatalog.PROVIDERS_URL + '/' + editingProviderPk, 'PUT', payload);
                closeDialog('providerDialog');
                showMessage('供应商信息已更新', 'success');
                setTimeout(function () { window.location.reload(); }, 400);
            } else {
                payload.slug = document.getElementById('providerSlug').value.trim();
                var result = await api(AiCatalog.PROVIDERS_URL, 'POST', payload);
                closeDialog('providerDialog');
                window.location.href = AiCatalog.PROVIDERS_URL + '/' + result.id;
            }
        } catch (error) {
            button.disabled = false;
            showDialogError('providerDialogError', error.message);
        }
    }

    async function removeProvider(pk) {
        var provider = catalog.find(function (item) {
            return String(item.provider_pk) === String(pk);
        });
        if (!provider) return;
        if (!confirm('确定删除供应商「' + provider.name + '」？被用户引用时无法删除。')) return;

        try {
            await api(AiCatalog.PROVIDERS_URL + '/' + pk, 'DELETE');
            showMessage('供应商已删除', 'success');
            setTimeout(function () { window.location.reload(); }, 400);
        } catch (error) {
            showMessage(error.message, 'error');
        }
    }

    function init() {
        bindCommon();
        catalog = AiCatalog.readJSON('ai-catalog-data') || [];
        renderProviders();

        var form = document.getElementById('providerForm');
        if (form) form.addEventListener('submit', submitProvider);
        AiCatalog.bindDialogBackdrop();

        document.addEventListener('click', function (event) {
            var btn = event.target.closest('[data-action]');
            if (!btn) return;
            var action = btn.dataset.action;

            if (action === 'open-provider-dialog') {
                openProviderDialog();
            } else if (action === 'edit-provider') {
                openProviderDialog(btn.dataset.providerPk);
            } else if (action === 'close-dialog') {
                closeDialog(btn.dataset.dialog);
            } else if (action === 'remove-provider') {
                removeProvider(btn.dataset.providerPk);
            }
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
