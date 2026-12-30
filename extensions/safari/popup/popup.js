// Popup controller

console.log('Popup loaded');

// Default API URL
const DEFAULT_API_URL = 'http://localhost:5001/knowledge_base';

document.addEventListener('DOMContentLoaded', () => {
  init();
});

async function init() {
  await loadSettings();
  setupEventListeners();
  loadRecentCaptures();
  checkAPIKeyStatus();
}

async function loadSettings() {
  return new Promise((resolve) => {
    chrome.storage.local.get(['apiUrl', 'apiKey'], (result) => {
      const apiUrl = result.apiUrl || DEFAULT_API_URL;
      const apiKey = result.apiKey || '';

      document.getElementById('apiUrl').value = apiUrl;
      document.getElementById('apiKeyInput').value = apiKey;

      resolve();
    });
  });
}

function normalizeApiUrl(apiUrl) {
  let url = (apiUrl || DEFAULT_API_URL).trim();
  if (!url.startsWith('http://') && !url.startsWith('https://')) {
    url = 'https://' + url;
  }
  return url.replace(/\/+$/, '');
}

function callChromePermissions(method, details) {
  return new Promise((resolve, reject) => {
    let settled = false;
    const done = (fn, val) => {
      if (!settled) {
        settled = true;
        fn(val);
      }
    };
    try {
      const res = chrome.permissions[method](details, (result) => {
        if (chrome.runtime && chrome.runtime.lastError) {
          done(reject, new Error(chrome.runtime.lastError.message));
        } else {
          done(resolve, result);
        }
      });
      if (res && typeof res.then === 'function') {
        res.then((v) => done(resolve, v), (e) => done(reject, e));
      }
    } catch (err) {
      done(reject, err);
    }
  });
}

// 动态申请目标域名 host 权限（Chrome MV3 授予后扩展跨域 fetch 不再受 CORS 限制）。
// 需在用户点击等手势中调用（在首次 await 前启动 request 以保留 transient activation）。
function ensureOriginPermission(apiUrl, requestIfNeeded) {
  if (!chrome.permissions || !chrome.permissions.contains) {
    return Promise.resolve(true);
  }
  let pattern;
  try {
    pattern = new URL(normalizeApiUrl(apiUrl)).origin + '/*';
  } catch (e) {
    return Promise.resolve(false);
  }
  const details = { origins: [pattern] };
  return callChromePermissions('contains', details)
    .then((has) => {
      if (has || !requestIfNeeded) return !!has;
      return callChromePermissions('request', details);
    })
    .catch(() => false);
}

function getSiteRootUrl(apiUrl) {
  const trimmed = (apiUrl || DEFAULT_API_URL).trim().replace(/\/+$/, '');
  if (trimmed.endsWith('/knowledge_base')) {
    return trimmed.slice(0, -'/knowledge_base'.length);
  }
  try {
    return new URL(trimmed).origin;
  } catch (e) {
    return trimmed;
  }
}

function setupEventListeners() {
  document.getElementById('quickNoteBtn').addEventListener('click', () => {
    chrome.storage.local.get(['apiUrl'], (result) => {
      const apiUrl = result.apiUrl || DEFAULT_API_URL;
      // 直接打开站点首页并自动弹出统一随记弹窗（?openEditor=1），不再跳已重定向的旧 quick-note 地址
      chrome.tabs.create({ url: `${getSiteRootUrl(apiUrl)}/?openEditor=1` });
    });
  });

  document.getElementById('knowledgeBaseBtn').addEventListener('click', () => {
    chrome.storage.local.get(['apiUrl'], (result) => {
      const apiUrl = result.apiUrl || DEFAULT_API_URL;
      // 直达知识库空间，少一次 /timeline -> /knowledge 重定向
      chrome.tabs.create({ url: `${getSiteRootUrl(apiUrl)}/knowledge/` });
    });
  });

  document.getElementById('settingsBtn').addEventListener('click', showSettingsModal);

  document.getElementById('closeModal').addEventListener('click', hideSettingsModal);

  document.getElementById('saveSettings').addEventListener('click', saveSettings);

  document.getElementById('testConnection').addEventListener('click', testConnection);

  // Close modal when clicking outside
  document.getElementById('settingsModal').addEventListener('click', (e) => {
    if (e.target.id === 'settingsModal') {
      hideSettingsModal();
    }
  });
}

function showSettingsModal() {
  document.getElementById('settingsModal').style.display = 'flex';
}

function hideSettingsModal() {
  document.getElementById('settingsModal').style.display = 'none';
}

async function saveSettings() {
  const apiUrl = document.getElementById('apiUrl').value.trim();
  const apiKey = document.getElementById('apiKeyInput').value.trim();

  const validatedUrl = normalizeApiUrl(apiUrl);
  // 在用户点击手势窗口内尽早发起域名权限申请（远程地址需要）
  const permPromise = ensureOriginPermission(validatedUrl, true);

  const settings = {
    apiUrl: validatedUrl || DEFAULT_API_URL,
    apiKey: apiKey
  };

  chrome.storage.local.set(settings, async () => {
    // Update UI
    document.getElementById('apiUrl').value = validatedUrl;
    const granted = await permPromise;
    checkAPIKeyStatus();
    loadRecentCaptures();

    if (granted) {
      alert('设置已保存！');
    } else {
      alert('设置已保存，但浏览器未授予该站点访问权限，远程请求可能被拦截。可在扩展详情页的「站点访问权限」中允许该域名。');
    }
    hideSettingsModal();
  });
}

async function testConnection() {
  const apiUrl = document.getElementById('apiUrl').value.trim();
  const apiKey = document.getElementById('apiKeyInput').value.trim();

  if (!apiUrl) {
    alert('请输入 API 地址');
    return;
  }

  const validatedUrl = normalizeApiUrl(apiUrl);
  // 同步在用户手势中发起权限申请 Promise，避免 await 后丢失手势上下文
  const permPromise = ensureOriginPermission(validatedUrl, true);

  updateConnectionStatus('testing', '正在测试连接...');

  const granted = await permPromise;
  if (!granted) {
    updateConnectionStatus('error', '浏览器未授予该域名访问权限，请在扩展详情页允许「站点访问权限」');
    return;
  }

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), 10000);

  try {
    // 调用专用密钥验证接口；401 表示密钥错误，绝不能当作连接成功
    const response = await fetch(`${validatedUrl}/api/plugin/validate`, {
      method: 'POST',
      headers: apiKey ? { 'X-API-Key': apiKey } : {},
      signal: controller.signal
    });

    if (response.status === 401 || response.status === 403) {
      updateConnectionStatus('error', 'API Key 无效或未填写，请检查后重试');
      return;
    }
    if (response.status === 404) {
      updateConnectionStatus('error', '验证接口不存在（HTTP 404），请检查 API 地址是否正确');
      return;
    }
    if (!response.ok) {
      updateConnectionStatus('error', `连接失败: HTTP ${response.status}`);
      return;
    }

    const data = await response.json().catch(() => ({}));
    if (data && data.success) {
      updateConnectionStatus('success', '连接成功！');
      document.getElementById('apiUrl').value = validatedUrl;
    } else {
      updateConnectionStatus('error', (data && data.error) || '密钥验证未通过');
    }
  } catch (error) {
    if (error && error.name === 'AbortError') {
      updateConnectionStatus('error', '连接超时（10 秒无响应），请检查服务器地址');
    } else if (error && String(error.message).includes('Failed to fetch')) {
      updateConnectionStatus('error', '无法连接服务器：请确认地址可访问、HTTPS 证书有效且已授予站点权限');
    } else {
      updateConnectionStatus('error', `连接失败: ${(error && error.message) || error}`);
    }
  } finally {
    clearTimeout(timeoutId);
  }
}

function updateConnectionStatus(status, text) {
  const statusEl = document.getElementById('connectionStatus');
  const dot = statusEl.querySelector('.status-dot');
  const textEl = statusEl.querySelector('.status-text');

  // Remove all status classes
  dot.classList.remove('testing', 'success', 'error');

  // Add new status class
  dot.classList.add(status);
  textEl.textContent = text;
}

// Get API base URL from storage
async function getAPIBaseURL() {
  return new Promise((resolve) => {
    chrome.storage.local.get(['apiUrl'], (result) => {
      resolve(result.apiUrl || DEFAULT_API_URL);
    });
  });
}

// Get API key from storage
function getAPIKey() {
  return new Promise((resolve) => {
    chrome.storage.local.get(['apiKey'], (result) => {
      resolve(result.apiKey);
    });
  });
}

async function loadRecentCaptures() {
  const container = document.getElementById('recentCaptures');
  const apiUrl = await getAPIBaseURL();

  // Show loading state
  container.innerHTML = '<p class="empty-state">加载中…</p>';

  try {
    const apiKey = await getAPIKey();

    if (!apiKey) {
      container.innerHTML = '<p class="empty-state">请配置 API 密钥</p>';
      return;
    }

    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 5000);

    const response = await fetch(`${apiUrl}/api/plugin/recent?limit=5`, {
      headers: {
        'X-API-Key': apiKey
      },
      signal: controller.signal
    });

    clearTimeout(timeoutId);

    if (!response.ok) {
      throw new Error(`API error: ${response.status}`);
    }

    const data = await response.json();
    const items = data.items || data.cards || [];

    if (!data.success || items.length === 0) {
      container.innerHTML = '<p class="empty-state">还没有采集内容。选中网页文字即可存入知识库「资料卡片」</p>';
      return;
    }

    const rootUrl = getSiteRootUrl(apiUrl);
    container.innerHTML = items.map(card => `
      <div class="capture-item" data-id="${card.id}" data-url="${escapeHtml(card.url || ('/knowledge/doc/' + card.id))}" style="cursor:pointer" title="点击打开知识库文档">
        <h4>${escapeHtml(card.title)}</h4>
        <p class="preview">${escapeHtml(truncateContent(card.content, 100))}</p>
        <span class="time">${formatTime(card.created_at)}</span>
      </div>
    `).join('');

    container.querySelectorAll('.capture-item').forEach(itemEl => {
      itemEl.addEventListener('click', () => {
        const rel = itemEl.getAttribute('data-url') || '/knowledge/';
        chrome.tabs.create({ url: rootUrl + rel });
      });
    });

  } catch (error) {
    console.error('Failed to load recent captures:', error);
    container.innerHTML = '<p class="empty-state">加载失败</p>';
  }
}

function checkAPIKeyStatus() {
  const statusEl = document.getElementById('syncStatus');

  chrome.storage.local.get(['apiKey'], (result) => {
    if (result.apiKey) {
      statusEl.className = 'status-indicator status-ok';
      statusEl.title = '已配置';
    } else {
      statusEl.className = 'status-indicator status-error';
      statusEl.title = '未配置 - 点击设置';
    }
  });
}

function escapeHtml(text) {
  const div = document.createElement('div');
  div.textContent = text;
  return div.innerHTML;
}

function truncateContent(content, maxLength) {
  if (!content) return '';
  const clean = String(content).replace(/[*#>`]/g, '').replace(/\s+/g, ' ').trim();
  if (clean.length <= maxLength) {
    return clean;
  }
  return clean.substring(0, maxLength) + '...';
}

function formatTime(timestamp) {
  const date = new Date(timestamp);
  const now = new Date();
  const diff = now - date;

  if (diff < 60000) return '刚刚';
  if (diff < 3600000) return `${Math.floor(diff / 60000)}分钟前`;
  if (diff < 86400000) return `${Math.floor(diff / 3600000)}小时前`;
  return date.toLocaleDateString();
}
