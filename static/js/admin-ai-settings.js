/**
 * AI 设置页：选择供应商与模型；API 密钥默认取供应商目录上的配置，
 * 个人 API 密钥仅作为可选覆盖。
 */
(function () {
    'use strict';

    var providerModels = [];
    var currentConfig = {};
    var baseUrlDirty = false;

    function readData() {
        var el = document.getElementById('ai-settings-data');
        if (!el) return;
        try {
            var data = JSON.parse(el.textContent) || {};
            providerModels = data.providerModels || [];
            currentConfig = data.currentConfig || {};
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

    function showError(resultDiv, data, fallback) {
        var message = (data && (data.error || data.message)) || fallback;
        setResult(resultDiv, '❌ ' + message, 'error');
    }

    function findProvider(slug) {
        return providerModels.find(function (item) { return item.id === slug; });
    }

    function selectedModelValue() {
        var select = document.getElementById('aiModel');
        var custom = document.getElementById('aiModelCustom');
        if (select && select.value === '__custom__') {
            return custom ? custom.value.trim() : '';
        }
        return select ? select.value : '';
    }

    function updateProviderFields(initial) {
        var providerSlug = document.getElementById('aiProvider').value;
        var provider = findProvider(providerSlug) || {};
        var modelSelect = document.getElementById('aiModel');
        var customInput = document.getElementById('aiModelCustom');
        var baseUrlInput = document.getElementById('aiBaseUrl');
        var keyHint = document.getElementById('providerKeyHint');
        var baseUrlHint = document.getElementById('baseUrlHint');

        if (keyHint) {
            if (provider.has_api_key) {
                keyHint.textContent = '✅ 该供应商已配置密钥（' + (provider.api_key_masked || '已保存') + '），选择模型保存即可使用。';
            } else if (provider.requires_base_url) {
                keyHint.textContent = '该供应商未预置密钥，可在下方填写个人 API 密钥，或由管理员在「编辑供应商」中配置。';
            } else {
                keyHint.textContent = '该供应商尚未配置密钥，请在「管理提供商与模型 → 编辑」中填入 API 密钥，或在下方填写个人密钥。';
            }
        }

        if (baseUrlInput) {
            if (!initial) baseUrlDirty = false;
            if (initial) {
                baseUrlInput.value = currentConfig.ai_base_url || provider.base_url || '';
            } else if (!baseUrlDirty) {
                baseUrlInput.value = (provider.requires_base_url || !provider.base_url)
                    ? (provider.base_url || '') : '';
            }
        }
        if (baseUrlHint) {
            baseUrlHint.textContent = provider.requires_base_url
                ? '该供应商需要可用的接口地址，默认带出目录中的 Base URL，可按需修改。'
                : '默认使用供应商目录中的 Base URL，一般无需修改。';
        }

        var details = (provider.model_details || []).filter(function (m) { return m.enabled !== false; });
        var selected = initial ? (currentConfig.ai_model || '') : '';
        var preferred = selected || provider.default_model || (details[0] && details[0].model_id) || '';

        modelSelect.innerHTML = '';
        details.forEach(function (m) {
            var opt = document.createElement('option');
            opt.value = m.model_id;
            opt.textContent = (m.display_name && m.display_name !== m.model_id)
                ? (m.display_name + ' (' + m.model_id + ')') : m.model_id;
            modelSelect.appendChild(opt);
        });

        if (provider.allow_custom_model || (preferred && !details.some(function (m) { return m.model_id === preferred; }))) {
            var customOpt = document.createElement('option');
            customOpt.value = '__custom__';
            customOpt.textContent = '自定义模型…';
            modelSelect.appendChild(customOpt);
        }

        if (preferred && Array.from(modelSelect.options).some(function (o) { return o.value === preferred; })) {
            modelSelect.value = preferred;
            customInput.value = '';
            customInput.style.display = 'none';
        } else if (preferred) {
            modelSelect.value = '__custom__';
            customInput.value = selected || preferred;
            customInput.style.display = 'block';
        } else {
            customInput.value = '';
            customInput.style.display = modelSelect.value === '__custom__' ? 'block' : 'none';
        }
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
            ai_model: selectedModelValue(),
            ai_api_key: document.getElementById('apiKey').value.trim(),
            ai_base_url: document.getElementById('aiBaseUrl').value.trim()
        };
        if (!payload.ai_model) {
            showError(resultDiv, null, '请先选择模型');
            return;
        }
        try {
            var data = await AppHttp.postJSON('/admin/ai/test', payload, { acceptErrors: true, silent: true });
            if (data && data.success) {
                setResult(resultDiv, '✅ ' + (data.message || '连接成功'), 'success');
            } else {
                showError(resultDiv, data, '测试失败');
            }
        } catch (error) {
            setResult(resultDiv, '❌ 测试失败: ' + AppHttp.describe(error), 'error');
        }
    }

    async function saveAiConfig() {
        var resultDiv = document.getElementById('testResult');
        setResult(resultDiv, '正在保存模型设置...', '');
        var payload = {
            ai_provider: document.getElementById('aiProvider').value,
            ai_model: selectedModelValue(),
            ai_base_url: document.getElementById('aiBaseUrl').value.trim(),
            ai_api_key: document.getElementById('apiKey').value.trim()
        };
        var clearBox = document.getElementById('clearPersonalKey');
        if (clearBox && clearBox.checked && !payload.ai_api_key) {
            payload.clear_ai_api_key = true;
        }
        if (!payload.ai_model) {
            showError(resultDiv, null, '请先选择或填写模型');
            return;
        }
        try {
            var data = await AppHttp.postJSON('/admin/ai/configure', payload, {
                acceptErrors: true,
                silent: true
            });
            if (data && data.success) {
                setResult(resultDiv, '✅ AI 设置已保存，正在刷新...', 'success');
                setTimeout(function () { window.location.reload(); }, 500);
            } else {
                showError(resultDiv, data, '保存失败');
            }
        } catch (error) {
            setResult(resultDiv, '❌ 保存失败: ' + AppHttp.describe(error), 'error');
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
        var providerSelect = document.getElementById('aiProvider');
        if (providerSelect) {
            providerSelect.addEventListener('change', function () { updateProviderFields(false); });
        }
        var modelSelect = document.getElementById('aiModel');
        if (modelSelect) {
            modelSelect.addEventListener('change', function () {
                var customInput = document.getElementById('aiModelCustom');
                customInput.style.display = modelSelect.value === '__custom__' ? 'block' : 'none';
            });
        }
        var baseUrlInput = document.getElementById('aiBaseUrl');
        if (baseUrlInput) {
            baseUrlInput.addEventListener('input', function () { baseUrlDirty = true; });
        }
        updateProviderFields(true);

        document.addEventListener('click', function (event) {
            var btn = event.target.closest('[data-action]');
            if (!btn || btn.disabled) return;
            var action = btn.dataset.action;
            if (action === 'save-feature') saveFeature();
            else if (action === 'save-ai-config') saveAiConfig();
            else if (action === 'test-config') testConfig();
            else if (action === 'save-embedding') saveEmbedding();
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
