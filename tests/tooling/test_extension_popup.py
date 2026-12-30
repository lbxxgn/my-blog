"""P1-7 回归：扩展测试连接、远程权限申请与 legacy validate 接口契约。"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from backend.models import generate_api_key

PROJECT_ROOT = Path(__file__).resolve().parents[2]

NODE_DRIVER = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert').strict;

const popupPath = process.argv[1];
const source = fs.readFileSync(popupPath, 'utf8');

function createEnv({useCallbackPermissions = false} = {}) {
  const elements = {};
  function getEl(id) {
    if (!elements[id]) {
      const dotClasses = new Set();
      const dot = {
        classList: {
          add: (c) => dotClasses.add(c),
          remove: (...cs) => cs.forEach((c) => dotClasses.delete(c)),
        },
      };
      const textEl = {textContent: ''};
      elements[id] = {
        id, value: '', style: {},
        addEventListener: () => {},
        querySelector: (sel) => (sel === '.status-dot' ? dot : textEl),
        _dotClasses: dotClasses,
        _textEl: textEl,
      };
    }
    return elements[id];
  }

  const store = {apiUrl: '', apiKey: ''};
  const permissionRequests = [];
  const fetchCalls = [];
  const alerts = [];
  const env = {
    alerts,
    permissionRequests,
    fetchCalls,
    store,
    grantedOrigins: new Set(['http://localhost:5001/*']),
    grantResult: true,
    fetchBehavior: null,
    elements: getEl,
  };

  const chrome = {
    runtime: {},
    storage: {
      local: {
        get: (keys, cb) => cb(store),
        set: (obj, cb) => { Object.assign(store, obj); if (cb) cb(); },
      },
    },
    tabs: {create: () => {}},
    permissions: {
      contains: (details, cb) => {
        const has = env.grantedOrigins.has(details.origins[0]);
        if (useCallbackPermissions) { cb(has); return undefined; }
        return Promise.resolve(has);
      },
      request: (details, cb) => {
        permissionRequests.push(details.origins[0]);
        const ok = env.grantResult;
        if (ok) env.grantedOrigins.add(details.origins[0]);
        if (useCallbackPermissions) { cb(ok); return undefined; }
        return Promise.resolve(ok);
      },
    },
  };

  const context = {
    console: {log: () => {}, warn: () => {}, error: () => {}},
    document: {
      addEventListener: () => {},
      getElementById: getEl,
      querySelector: () => null,
    },
    chrome,
    alert: (msg) => alerts.push(msg),
    AbortController,
    URL,
    setTimeout,
    clearTimeout,
    fetch: (url, opts) => {
      fetchCalls.push({url, opts});
      return env.fetchBehavior(url, opts);
    },
  };
  vm.createContext(context);
  vm.runInContext(source, context, {filename: popupPath});
  return {context, env};
}

(async () => {
  const useCallback = process.argv[2] === 'callback';
  const {context, env} = createEnv({useCallbackPermissions: useCallback});

  // 1. 401 必须显示红灯错误，而不是“连接成功！”
  env.elements('apiUrl').value = 'http://localhost:5001/knowledge_base';
  env.elements('apiKeyInput').value = 'wrong-key';
  env.fetchBehavior = async () => ({ok: false, status: 401, json: async () => ({})});
  await vm.runInContext('testConnection()', context);
  assert.equal(env.elements('connectionStatus')._dotClasses.has('error'), true);
  assert.equal(env.elements('connectionStatus')._dotClasses.has('success'), false);
  assert.ok(env.elements('connectionStatus')._textEl.textContent.includes('无效'));
  assert.equal(env.fetchCalls[0].url, 'http://localhost:5001/knowledge_base/api/plugin/validate');
  assert.equal(env.fetchCalls[0].opts.method, 'POST');

  // 2. 200 + success=true 才显示连接成功
  env.fetchCalls.length = 0;
  env.fetchBehavior = async () => ({ok: true, status: 200, json: async () => ({success: true, user_id: 1})});
  await vm.runInContext('testConnection()', context);
  assert.equal(env.elements('connectionStatus')._dotClasses.has('success'), true);
  assert.equal(env.elements('connectionStatus')._textEl.textContent, '连接成功！');

  // 3. 200 但 body success=false 也不能误报成功
  env.fetchBehavior = async () => ({ok: true, status: 200, json: async () => ({success: false, error: 'bad key'})});
  await vm.runInContext('testConnection()', context);
  assert.equal(env.elements('connectionStatus')._dotClasses.has('error'), true);

  // 4. 远程域名请求 optional host 权限；拒绝授权时给出明确提示且不发请求
  env.fetchCalls.length = 0;
  env.elements('apiUrl').value = 'https://blog.example.com/knowledge_base';
  env.grantResult = false;
  await vm.runInContext('testConnection()', context);
  assert.deepEqual(env.permissionRequests, ['https://blog.example.com/*']);
  assert.equal(env.fetchCalls.length, 0, '未授权域名不应继续发起 fetch');
  assert.equal(env.elements('connectionStatus')._dotClasses.has('error'), true);
  assert.ok(env.elements('connectionStatus')._textEl.textContent.includes('权限'));

  // 5. 允许远程域名权限后正常调用；站点根地址也能用 legacy /api/plugin/validate
  env.permissionRequests.length = 0;
  env.grantResult = true;
  env.elements('apiUrl').value = 'https://blog.example.com';
  env.fetchCalls.length = 0;
  env.fetchBehavior = async () => ({ok: true, status: 200, json: async () => ({success: true, user_id: 1})});
  await vm.runInContext('testConnection()', context);
  assert.deepEqual(env.permissionRequests, ['https://blog.example.com/*']);
  assert.equal(env.fetchCalls[0].url, 'https://blog.example.com/api/plugin/validate');
  assert.equal(env.elements('connectionStatus')._dotClasses.has('success'), true);

  console.log('popup.js behavior checks passed');
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""


@pytest.mark.parametrize('mode', ['promise', 'callback'])
def test_popup_js_test_connection_and_permissions_via_node(mode):
    if not shutil.which('node'):
        pytest.skip('node not available')
    proc = subprocess.run(
        ['node', '-e', NODE_DRIVER, str(PROJECT_ROOT / 'extensions/browser/popup/popup.js'), mode],
        capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, f'stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}'


def test_legacy_plugin_validate_csrf_exempt_and_auth(csrf_client, test_user):
    api_key = generate_api_key(test_user['id'])

    ok_resp = csrf_client.post('/api/plugin/validate', headers={'X-API-Key': api_key})
    assert ok_resp.status_code == 200
    assert ok_resp.get_json()['success'] is True

    bad_resp = csrf_client.post('/api/plugin/validate', headers={'X-API-Key': 'bad-key-123'})
    assert bad_resp.status_code == 401

    canonical_bad = csrf_client.post(
        '/knowledge_base/api/plugin/validate', headers={'X-API-Key': 'bad-key-123'}
    )
    assert canonical_bad.status_code == 401


def test_both_manifests_declare_optional_host_permissions():
    for rel in ('extensions/browser/manifest.json', 'extensions/safari/manifest.json'):
        manifest = json.loads((PROJECT_ROOT / rel).read_text(encoding='utf-8'))
        assert manifest.get('host_permissions') == ['http://localhost:5001/*']
        optional = manifest.get('optional_host_permissions') or []
        assert 'https://*/*' in optional and 'http://*/*' in optional
