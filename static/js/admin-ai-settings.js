/**
 * AI 设置页：多供应商配置（保存/编辑/删除/切换当前模型）+ 功能开关 + Embedding 设置。
 *
 * 供应商目录、当前配置与已保存配置通过 <script type="application/json" id="ai-settings-data"> 传入。
 */
(function () {
    'use strict';

    var providerModels = [];
    var currentConfig = {};
    var savedConfigs = [];
    var editingId = null;
    var DEFAULT_KEY_HINT = '密钥加密存储且不在页面回显；编辑已有配置时留空表示保持现有密钥不变。';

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

    function selectedModel() {
        var custom = document.getElementById('aiModelCustom');
        if (custom && custom.value.trim()) return custom.value.trim();
        var select = document.getElementById('aiModel');
        return select ? select.value : '';
    }

    function preferredModelForProvider(providerSlug) {
        if (editingId) {
            var editing = findSavedConfig(editingId);
            if (editing && editing.provider === providerSlug) return editing.model || '';
        }
        if (currentConfig && currentConfig.ai_provider === providerSlug && currentConfig.ai_model) {
            return currentConfig.ai_model;
        }
        var saved = savedConfigs.find(function (item) { return item.provider === providerSlug; });
        return saved ? (saved.model || '') : '';
    }

    function updateModelOptions(preferredModel) {
        var providerSelect = document.getElementById('aiProvider');
        var modelSelect = document.getElementById('aiModel');
        var customModelInput = document.getElementById('aiModelCustom');
        var baseUrlItem = document.getElementById('baseUrlItem');
        if (!providerSelect || !modelSelect || !customModelInput || !baseUrlItem) return;

        var provider = providerSelect.value;
        var providerInfo = findProvider(provider);
        modelSelect.innerHTML = '';
        if (!providerInfo) {
            customModelInput.style.display = 'none';
            baseUrlItem.style.display = 'none';
            return;
        }

        var wanted = preferredModel === undefined
            ? preferredModelForProvider(provider)
            : preferredModel;

        var details = providerInfo.model_details || [];
        var visibleModels = details.filter(function (model) {
            return model.enabled || (wanted && model.model_id === wanted);
        });

        var selected = wanted;
        if (!visibleModels.some(function (m) { return m.model_id === selected; })) {
            selected = providerInfo.default_model || '';
        }
        if (!selected || !visibleModels.some(function (m) { return m.model_id === selected; })) {
            var firstEnabled = visibleModels.find(function (m) { return m.enabled; });
            selected = firstEnabled ? firstEnabled.model_id : '';
        }

        visibleModels.forEach(function (model) {
            var option = document.createElement('option');
            option.value = model.model_id;
            var label = model.display_name && model.display_name !== model.model_id
                ? model.display_name + ' (' + model.model_id + ')'
                : model.model_id;
            option.textContent = label + (model.enabled ? '' : '（已停用）');
            option.disabled = !model.enabled && model.model_id !== wanted;
            if (model.model_id === selected) option.selected = true;
            modelSelect.appendChild(option);
        });

        var wantedIsEnabled = Boolean(wanted) && visibleModels.some(function (m) {
            return m.enabled && m.model_id === wanted;
        });
        var needsCustom = visibleModels.length === 0
            || Boolean(providerInfo.allow_custom_model)
            || (Boolean(wanted) && !wantedIsEnabled);

        if (needsCustom) {
            customModelInput.style.display = 'block';
            customModelInput.value = (wanted && !wantedIsEnabled) ? wanted : '';
            customModelInput.placeholder = visibleModels.length === 0
                ? '必填：填写模型 ID，例如 gpt-4o-mini'
                : '可选：填写控制台中的实际模型 ID，优先级高于下拉框';
        } else {
            customModelInput.style.display = 'none';
            customModelInput.value = '';
        }
        modelSelect.style.display = visibleModels.length === 0 ? 'none' : 'block';

        baseUrlItem.style.display = providerInfo.requires_base_url ? 'block' : 'none';
    }

    function resetForm() {
        editingId = null;
        var hiddenId = document.getElementById('aiConfigId');
        var providerSelect = document.getElementById('aiProvider');
        var baseUrlInput = document.getElementById('aiBaseUrl');
        var apiKeyInput = document.getElementById('apiKey');
        var apiKeyHint = document.getElementById('apiKeyHint');
        var title = document.getElementById('providerFormTitle');
        var activate = document.getElementById('aiConfigActivate');
        var saveBtn = document.querySelector('[data-action="save-provider-config"]');
        var cancelBtn = document.querySelector('[data-action="cancel-edit"]');
        var testResult = document.getElementById('testResult');
        if (!providerSelect || !baseUrlInput || !apiKeyInput || !activate) return;

        if (hiddenId) hiddenId.value = '';
        providerSelect.disabled = false;
        if (currentConfig && currentConfig.ai_provider && findProvider(currentConfig.ai_provider)) {
            providerSelect.value = currentConfig.ai_provider;
        } else if (providerModels.length && !findProvider(providerSelect.value)) {
            providerSelect.value = providerModels[0].id;
        }

        baseUrlInput.value = '';
        apiKeyInput.value = '';
        apiKeyInput.placeholder = 'sk-...';
        if (apiKeyHint) apiKeyHint.textContent = DEFAULT_KEY_HINT;
        if (title) title.textContent = '添加供应商配置';
        if (saveBtn) saveBtn.textContent = '保存供应商配置';
        if (cancelBtn) cancelBtn.classList.add('u-hidden');
        if (testResult) testResult.style.display = 'none';
        setActivateState(savedConfigs.length === 0, savedConfigs.length === 0);
        updateModelOptions();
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
        editingId = config.id;
        var hiddenId = document.getElementById('aiConfigId');
        var providerSelect = document.getElementById('aiProvider');
        var baseUrlInput = document.getElementById('aiBaseUrl');
        var apiKeyInput = document.getElementById('apiKey');
        var apiKeyHint = document.getElementById('apiKeyHint');
        var title = document.getElementById('providerFormTitle');
        var saveBtn = document.querySelector('[data-action="save-provider-config"]');
        var cancelBtn = document.querySelector('[data-action="cancel-edit"]');
        var testResult = document.getElementById('testResult');

        if (hiddenId) hiddenId.value = String(config.id);
        if (providerSelect) {
            providerSelect.value = config.provider;
            providerSelect.disabled = true;
        }
        updateModelOptions(config.model || '');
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
                : '该配置还没有保存密钥，请填写 API 密钥。';
        }
        if (title) title.textContent = '编辑供应商配置';
        if (saveBtn) saveBtn.textContent = '保存修改';
        if (cancelBtn) cancelBtn.classList.remove('u-hidden');
        if (testResult) testResult.style.display = 'none';
        setActivateState(config.is_active, config.is_active);
        if (title && title.scrollIntoView) {
            title.scrollIntoView({ behavior: 'smooth', block: 'start' });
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
            ai_model: selectedModel(),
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
        setResult(resultDiv, '正在保存配置...', '');
        var payload = {
            provider: document.getElementById('aiProvider').value,
            model: selectedModel(),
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
                setResult(resultDiv, '✅ ' + (data.message || '配置已保存') + '，正在刷新...', 'success');
                setTimeout(function () { window.location.reload(); }, 500);
            } else {
                showError(resultDiv, data, '保存失败');
            }
        } catch (error) {
            setResult(resultDiv, '❌ 保存失败: ' + AppHttp.describe(error), 'error');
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
        var message = '确定删除这条供应商配置吗？';
        if (config && config.is_active) {
            message = savedConfigs.length > 1
                ? '这是当前使用的配置，删除后会自动切换到其他已保存配置，确定删除吗？'
                : '这是最后一条配置，删除后将清空当前 AI 配置，确定删除吗？';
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
                setResult(resultDiv, '✅ ' + data.message, 'success');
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
        updateModelOptions();
        resetForm();

        var providerSelect = document.getElementById('aiProvider');
        if (providerSelect) {
            providerSelect.addEventListener('change', function () {
                if (!editingId) updateModelOptions();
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
            else if (action === 'cancel-edit') resetForm();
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