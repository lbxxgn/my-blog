/**
 * AI 设置页：供应商密钥按供应商保存（一份密钥 + Base URL），模型单独选择。
 */
(function () {
    'use strict';

    var providerModels = [];
    var currentConfig = {};
    var savedConfigs = [];
    var editingId = null;
    var DEFAULT_KEY_HINT = '密钥按供应商保存并加密，不在页面回显；编辑已有供应商时留空表示保持现有密钥不变。';

    function readData() {
        var el = document.getElementById('ai-settings-data');
        if (!el) return;
        try {
            var data = JSON.parse(el.textContent) || {};
            providerModels = data.providerModels || [];
            currentConfig = data.currentConfig || {};
            savedConfigs = data.savedConfigs || [];
        } catch (error) {
            console.error('Failed to parse AI settings data:', error);
        }
    }

    function setResult(resultDiv, text, state) {
        if (!resultDiv) return;
        resultDiv.style.display = 'block';
        resultDiv.className = 'ai-test-result' + (state ? ' ' + state : '');
        resultDiv.textContent = text;
    }

    function findProvider(slug) {
        return providerModels.find(function (item) { return item.id === slug; });
    }

    function findSavedConfig(id) {
        var numericId = Number(id);
        return savedConfigs.find(function (item) { return Number(item.id) === numericId; });
    }

    function populateProviderSelect(selectedSlug) {
        var select = document.getElementById('aiProvider');
        if (!select) return;
        var configured = {};
        savedConfigs.forEach(function (item) { configured[item.provider] = true; });
        select.innerHTML = '';
        var candidates = providerModels.filter(function (provider) {
            if (editingId) return true;
            return !configured[provider.id];
        });
        if (!candidates.length) {
            var empty = document.createElement('option');
            empty.value = '';
            empty.textContent = '所有供应商都已添加密钥';
            select.appendChild(empty);
            return;
        }
        candidates.forEach(function (provider) {
            var option = document.createElement('option');
            option.value = provider.id;
            option.textContent = provider.name + ' - ' + (provider.description || '')
                + (provider.enabled ? '' : '（已停用）');
            if (provider.id === selectedSlug) option.selected = true;
            select.appendChild(option);
        });
        if (selectedSlug && candidates.some(function (item) { return item.id === selectedSlug; })) {
            select.value = selectedSlug;
        }
    }

    function updateBaseUrlVisibility() {
        var select = document.getElementById('aiProvider');
        var item = document.getElementById('baseUrlItem');
        if (!select || !item) return;
        var provider = findProvider(select.value);
        item.classList.toggle('u-hidden', !(provider && provider.requires_base_url));
    }

    function showProviderDialog() {
        var dialog = document.getElementById('providerDialog');
        if (!dialog) return;
        if (typeof dialog.showModal === 'function') {
            if (!dialog.open) dialog.showModal();
        } else {
            dialog.setAttribute('open', 'open');
        }
    }

    function hideProviderDialog() {
        var dialog = document.getElementById('providerDialog');
        if (!dialog) return;
        if (typeof dialog.close === 'function') {
            if (dialog.open) dialog.close();
        } else {
            dialog.removeAttribute('open');
        }
    }

    function resetProviderForm() {
        editingId = null;
        var hiddenId = document.getElementById('aiConfigId');
        var providerSelect = document.getElementById('aiProvider');
        var baseUrlInput = document.getElementById('aiBaseUrl');
        var apiKeyInput = document.getElementById('apiKey');
        var apiKeyHint = document.getElementById('apiKeyHint');
        var title = document.getElementById('providerDialogTitle');
        var activate = document.getElementById('aiConfigActivate');
        var saveBtn = document.querySelector('[data-action="save-provider-config"]');
        var testResult = document.getElementById('testResult');
        if (!providerSelect || !baseUrlInput || !apiKeyInput || !activate) return;

        if (hiddenId) hiddenId.value = '';
        providerSelect.disabled = false;
        populateProviderSelect();
        updateBaseUrlVisibility();

        baseUrlInput.value = '';
        apiKeyInput.value = '';
        apiKeyInput.placeholder = 'sk-...';
        if (apiKeyHint) apiKeyHint.textContent = DEFAULT_KEY_HINT;
        if (title) title.textContent = '添加供应商';
        if (saveBtn) saveBtn.textContent = '保存供应商';
        if (testResult) testResult.style.display = 'none';
        setActivateState(savedConfigs.length === 0, savedConfigs.length === 0);
    }

    function openAddProviderDialog() {
        resetProviderForm();
        var providerSelect = document.getElementById('aiProvider');
        if (providerSelect && !providerSelect.value) {
            var resultDiv = document.getElementById('savedConfigResult');
            showError(resultDiv, null, '所有供应商都已添加密钥，可直接编辑已有供应商');
            return;
        }
        showProviderDialog();
    }

    function setActivateState(checked, disabled) {
        var activate = document.getElementById('aiConfigActivate');
        if (activate) {
            activate.checked = Boolean(checked);
            activate.disabled = Boolean(disabled);
        }
    }

    function openEditConfig(id) {
        var config = findSavedConfig(id);
        if (!config) return;
        resetProviderForm();
        editingId = config.id;
        var hiddenId = document.getElementById('aiConfigId');
        var providerSelect = document.getElementById('aiProvider');
        var baseUrlInput = document.getElementById('aiBaseUrl');
        var apiKeyInput = document.getElementById('apiKey');
        var apiKeyHint = document.getElementById('apiKeyHint');
        var title = document.getElementById('providerDialogTitle');
        var saveBtn = document.querySelector('[data-action="save-provider-config"]');
        var testResult = document.getElementById('testResult');

        if (hiddenId) hiddenId.value = String(config.id);
        if (providerSelect) {
            populateProviderSelect(config.provider);
            providerSelect.value = config.provider;
            providerSelect.disabled = true;
        }
        updateBaseUrlVisibility();
        if (baseUrlInput) baseUrlInput.value = config.base_url || '';
        if (apiKeyInput) {
            apiKeyInput.value = '';
            apiKeyInput.placeholder = config.api_key_masked
                ? '已保存 ' + config.api_key_masked + '，留空保持不变'
                : '请填写 API 密钥';
        }
        if (apiKeyHint) {
            apiKeyHint.textContent = config.api_key_masked
                ? '已保存 ' + config.api_key_masked + '；留空保持现有密钥不变，填写则替换为新密钥。'
                : '该供应商还没有保存密钥，请填写 API 密钥。';
        }
        if (title) title.textContent = '编辑供应商：' + config.provider_name;
        if (saveBtn) saveBtn.textContent = '保存密钥修改';
        if (testResult) testResult.style.display = 'none';
        setActivateState(config.is_active, config.is_active);
        showProviderDialog();
    }

    function populateModelConfigSelect(preferredId) {
        var select = document.getElementById('modelConfigSelect');
        var empty = document.getElementById('modelConfigEmpty');
        var form = document.getElementById('modelConfigForm');
        if (!select || !empty || !form) return;
        if (!savedConfigs.length) {
            select.innerHTML = '';
            form.classList.add('u-hidden');
            empty.classList.remove('u-hidden');
            return;
        }
        empty.classList.add('u-hidden');
        form.classList.remove('u-hidden');
        select.innerHTML = '';
        savedConfigs.forEach(function (config) {
            var option = document.createElement('option');
            option.value = String(config.id);
            option.textContent = config.provider_name + (config.is_active ? '（当前使用）' : '');
            select.appendChild(option);
        });
        var target = preferredId;
        if (target && !findSavedConfig(target)) target = null;
        if (!target) {
            var active = savedConfigs.find(function (item) { return item.is_active; });
            target = active ? active.id : savedConfigs[0].id;
        }
        select.value = String(target);
        updateModelFieldsForSelectedConfig();
    }

    function selectedModelValue() {
        var custom = document.getElementById('aiModelCustom');
        var select = document.getElementById('aiModel');
        if (custom && custom.style.display !== 'none' && custom.value.trim()) {
            return custom.value.trim();
        }
        return select ? select.value : '';
    }

    function updateModelFieldsForSelectedConfig() {
        var configSelect = document.getElementById('modelConfigSelect');
        var modelSelect = document.getElementById('aiModel');
        var customModelInput = document.getElementById('aiModelCustom');
        var hint = document.getElementById('modelHint');
        var activate = document.getElementById('modelActivate');
        if (!configSelect || !modelSelect || !customModelInput) return;

        var config = findSavedConfig(configSelect.value);
        var provider = config ? findProvider(config.provider) : null;
        modelSelect.innerHTML = '';
        if (!config || !provider) {
            modelSelect.style.display = 'none';
            customModelInput.style.display = 'none';
            return;
        }

        var currentModel = config.model || '';
        var details = provider.model_details || [];
        var visibleModels = details.filter(function (model) {
            return model.enabled || (currentModel && model.model_id === currentModel);
        });
        var selected = currentModel;
        if (!visibleModels.some(function (model) { return model.model_id === selected; })) {
            selected = provider.default_model || '';
        }
        if (!selected || !visibleModels.some(function (model) { return model.model_id === selected; })) {
            var firstEnabled = visibleModels.find(function (model) { return model.enabled; });
            selected = firstEnabled ? firstEnabled.model_id : '';
        }
        visibleModels.forEach(function (model) {
            var option = document.createElement('option');
            option.value = model.model_id;
            var label = model.display_name && model.display_name !== model.model_id
                ? model.display_name + ' (' + model.model_id + ')'
                : model.model_id;
            option.textContent = label + (model.enabled ? '' : '（已停用）');
            option.disabled = !model.enabled && model.model_id !== currentModel;
            if (model.model_id === selected) option.selected = true;
            modelSelect.appendChild(option);
        });

        var needsCustom = Boolean(provider.allow_custom_model) || visibleModels.length === 0;
        if (needsCustom) {
            customModelInput.style.display = 'block';
            var currentInList = visibleModels.some(function (model) {
                return model.model_id === currentModel;
            });
            customModelInput.value = currentModel && !currentInList ? currentModel : '';
            customModelInput.placeholder = visibleModels.length === 0
                ? '必填：填写模型 ID，例如 gpt-4o-mini'
                : '可选：填写控制台中的实际模型 ID，优先级高于下拉框';
        } else {
            customModelInput.style.display = 'none';
            customModelInput.value = '';
        }
        modelSelect.style.display = visibleModels.length === 0 ? 'none' : 'block';
        if (hint) {
            hint.textContent = provider.allow_custom_model
                ? '该供应商允许自定义模型：可直接填写模型 ID；同一供应商下换模型不会改动已保存密钥。'
                : '从该供应商已启用的模型中选择；切换模型不会改动已保存密钥。';
        }
        if (activate) {
            activate.disabled = Boolean(config.is_active);
            activate.checked = true;
        }
    }

    function showError(resultDiv, data, fallback) {
        var message = (data && (data.error || data.message)) || fallback;
        setResult(resultDiv, '❌ ' + message, 'error');
    }

    async function saveFeature() {
        var resultDiv = document.getElementById('featureResult');
        var enabled = document.getElementById('aiEnabled').checked;
        setResult(resultDiv, '正在保存功能开关...', '');
        try {
            var data = await AppHttp.postJSON('/admin/ai/configure', {
                ai_tag_generation_enabled: enabled
            }, { acceptErrors: true, silent: true });
            if (data && data.success) {
                setResult(resultDiv, enabled ? '✅ 已启用 AI 助手功能' : '✅ 已关闭 AI 助手功能', 'success');
            } else {
                showError(resultDiv, data, '保存失败');
            }
        } catch (error) {
            setResult(resultDiv, '❌ 保存失败: ' + AppHttp.describe(error), 'error');
        }
    }

    async function testConfig() {
        var resultDiv = document.getElementById('testResult');
        setResult(resultDiv, '正在测试连接...', '');
        var payload = {
            ai_provider: document.getElementById('aiProvider').value,
            ai_api_key: document.getElementById('apiKey').value,
            ai_base_url: document.getElementById('aiBaseUrl').value.trim()
        };
        if (editingId) payload.ai_config_id = editingId;

        try {
            var data = await AppHttp.postJSON('/admin/ai/test', payload, { silent: true });
            if (data && data.success) {
                setResult(resultDiv, '✅ ' + data.message, 'success');
            } else {
                showError(resultDiv, data, '测试失败');
            }
        } catch (error) {
            setResult(resultDiv, '❌ 测试失败: ' + AppHttp.describe(error), 'error');
        }
    }

    async function saveProviderConfig() {
        var resultDiv = document.getElementById('testResult');
        var providerValue = document.getElementById('aiProvider').value;
        if (!providerValue) {
            showError(resultDiv, null, '请选择要添加的供应商');
            return;
        }
        setResult(resultDiv, '正在保存供应商密钥...', '');
        var payload = {
            provider: providerValue,
            api_key: document.getElementById('apiKey').value.trim(),
            base_url: document.getElementById('aiBaseUrl').value.trim(),
            activate: document.getElementById('aiConfigActivate').checked
        };
        if (editingId) payload.id = editingId;

        try {
            var data = await AppHttp.postJSON('/admin/ai/providers', payload, {
                acceptErrors: true,
                silent: true
            });
            if (data && data.success) {
                setResult(resultDiv, '✅ ' + (data.message || '供应商密钥已保存') + '，正在刷新...', 'success');
                setTimeout(function () { window.location.reload(); }, 500);
            } else {
                showError(resultDiv, data, '保存失败');
            }
        } catch (error) {
            setResult(resultDiv, '❌ 保存失败: ' + AppHttp.describe(error), 'error');
        }
    }

    async function saveProviderModel() {
        var resultDiv = document.getElementById('modelResult');
        var configId = document.getElementById('modelConfigSelect').value;
        if (!configId) {
            showError(resultDiv, null, '请先选择已配置的供应商');
            return;
        }
        var model = selectedModelValue();
        if (!model) {
            showError(resultDiv, null, '请选择或填写模型');
            return;
        }
        setResult(resultDiv, '正在保存模型选择...', '');
        try {
            var data = await AppHttp.postJSON('/admin/ai/providers/' + configId + '/model', {
                model: model,
                activate: document.getElementById('modelActivate').checked
            }, { acceptErrors: true, silent: true });
            if (data && data.success) {
                setResult(resultDiv, '✅ ' + (data.message || '模型选择已保存') + '，正在刷新...', 'success');
                setTimeout(function () { window.location.reload(); }, 500);
            } else {
                showError(resultDiv, data, '保存模型失败');
            }
        } catch (error) {
            setResult(resultDiv, '❌ 保存模型失败: ' + AppHttp.describe(error), 'error');
        }
    }

    async function activateConfig(id) {
        var resultDiv = document.getElementById('savedConfigResult');
        setResult(resultDiv, '正在切换当前模型...', '');
        try {
            var data = await AppHttp.postJSON('/admin/ai/providers/' + id + '/activate', {}, {
                acceptErrors: true,
                silent: true
            });
            if (data && data.success) {
                setResult(resultDiv, '✅ ' + (data.message || '已切换') + '，正在刷新...', 'success');
                setTimeout(function () { window.location.reload(); }, 500);
            } else {
                showError(resultDiv, data, '切换失败');
            }
        } catch (error) {
            setResult(resultDiv, '❌ 切换失败: ' + AppHttp.describe(error), 'error');
        }
    }

    async function deleteConfig(id) {
        var config = findSavedConfig(id);
        var message = '确定删除这个供应商密钥配置吗？';
        if (config && config.is_active) {
            message = savedConfigs.length > 1
                ? '这是当前使用的供应商，删除后会自动切换到其他已保存配置，确定删除吗？'
                : '这是最后一条供应商配置，删除后将清空当前 AI 配置，确定删除吗？';
        }
        if (!window.confirm(message)) return;
        var resultDiv = document.getElementById('savedConfigResult');
        setResult(resultDiv, '正在删除配置...', '');
        try {
            var data = await AppHttp.postJSON('/admin/ai/providers/' + id + '/delete', {}, {
                acceptErrors: true,
                silent: true
            });
            if (data && data.success) {
                setResult(resultDiv, '✅ 配置已删除，正在刷新...', 'success');
                setTimeout(function () { window.location.reload(); }, 400);
            } else {
                showError(resultDiv, data, '删除失败');
            }
        } catch (error) {
            setResult(resultDiv, '❌ 删除失败: ' + AppHttp.describe(error), 'error');
        }
    }

    async function testSavedConfig(id) {
        var resultDiv = document.getElementById('savedConfigResult');
        setResult(resultDiv, '正在测试已保存配置...', '');
        try {
            var data = await AppHttp.postJSON('/admin/ai/providers/' + id + '/test', {}, {
                acceptErrors: true,
                silent: true
            });
            if (data && data.success) {
                setResult(resultDiv, '✅ ' + (data.message || '连接成功'), 'success');
            } else {
                showError(resultDiv, data, '测试失败');
            }
        } catch (error) {
            setResult(resultDiv, '❌ 测试失败: ' + AppHttp.describe(error), 'error');
        }
    }

    async function saveEmbedding() {
        var resultDiv = document.getElementById('embeddingTestResult');
        setResult(resultDiv, '正在保存 Embedding 配置...', '');
        var payload = {
            ai_embedding_enabled: document.getElementById('aiEmbeddingEnabled').checked,
            ai_embedding_base_url: document.getElementById('aiEmbeddingBaseUrl').value.trim(),
            ai_embedding_api_key: document.getElementById('aiEmbeddingApiKey').value,
            ai_embedding_model: document.getElementById('aiEmbeddingModel').value.trim()
        };
        try {
            var data = await AppHttp.postJSON('/admin/ai/configure', payload, {
                acceptErrors: true,
                silent: true
            });
            if (data && data.success) {
                setResult(resultDiv, '✅ Embedding 配置已保存！', 'success');
            } else {
                showError(resultDiv, data, '保存失败');
            }
        } catch (error) {
            setResult(resultDiv, '❌ 保存失败: ' + AppHttp.describe(error), 'error');
        }
    }

    async function testEmbeddingConnection() {
        var resultDiv = document.getElementById('embeddingTestResult');
        setResult(resultDiv, '正在测试 Embedding 连接...', '');
        var payload = {
            ai_embedding_base_url: document.getElementById('aiEmbeddingBaseUrl').value.trim(),
            ai_embedding_api_key: document.getElementById('aiEmbeddingApiKey').value,
            ai_embedding_model: document.getElementById('aiEmbeddingModel').value.trim()
        };
        try {
            var data = await AppHttp.postJSON('/admin/ai/embedding/test', payload, { silent: true });
            if (data && data.success) {
                setResult(resultDiv, '✅ ' + data.message, 'success');
            } else {
                showError(resultDiv, data, '测试失败');
            }
        } catch (error) {
            setResult(resultDiv, '❌ 测试失败: ' + AppHttp.describe(error), 'error');
        }
    }

    async function rebuildEmbeddings() {
        var resultDiv = document.getElementById('embeddingTestResult');
        setResult(resultDiv, '正在入队回填任务...', '');
        try {
            var data = await AppHttp.postJSON('/admin/ai/embeddings/rebuild', {}, { silent: true });
            if (data && data.success) {
                setResult(resultDiv, '✅ ' + data.message, 'success');
            } else {
                showError(resultDiv, data, '重建失败');
            }
        } catch (error) {
            setResult(resultDiv, '❌ 重建失败: ' + AppHttp.describe(error), 'error');
        }
    }

    function init() {
        readData();
        resetProviderForm();
        populateModelConfigSelect();

        var providerSelect = document.getElementById('aiProvider');
        if (providerSelect) {
            providerSelect.addEventListener('change', function () {
                if (editingId) return;
                var baseUrlInput = document.getElementById('aiBaseUrl');
                if (baseUrlInput) baseUrlInput.value = '';
                updateBaseUrlVisibility();
            });
        }
        var providerDialog = document.getElementById('providerDialog');
        if (providerDialog) {
            providerDialog.addEventListener('click', function (event) {
                if (event.target === providerDialog) hideProviderDialog();
            });
            providerDialog.addEventListener('close', function () {
                resetProviderForm();
            });
        }
        var modelConfigSelect = document.getElementById('modelConfigSelect');
        if (modelConfigSelect) {
            modelConfigSelect.addEventListener('change', function () {
                updateModelFieldsForSelectedConfig();
                var result = document.getElementById('modelResult');
                if (result) result.style.display = 'none';
            });
        }

        document.addEventListener('click', function (event) {
            var btn = event.target.closest('[data-action]');
            if (!btn || btn.disabled) return;
            var action = btn.dataset.action;
            if (action === 'save-feature') saveFeature();
            else if (action === 'save-embedding') saveEmbedding();
            else if (action === 'test-config') testConfig();
            else if (action === 'save-provider-config') saveProviderConfig();
            else if (action === 'save-provider-model') saveProviderModel();
            else if (action === 'open-provider-dialog') openAddProviderDialog();
            else if (action === 'close-provider-dialog') hideProviderDialog();
            else if (action === 'activate-config') activateConfig(btn.dataset.id);
            else if (action === 'test-saved-config') testSavedConfig(btn.dataset.id);
            else if (action === 'edit-config') openEditConfig(btn.dataset.id);
            else if (action === 'delete-config') deleteConfig(btn.dataset.id);
            else if (action === 'test-embedding') testEmbeddingConnection();
            else if (action === 'rebuild-embeddings') rebuildEmbeddings();
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();