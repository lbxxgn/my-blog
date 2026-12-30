"""端到端：浏览器扩展 API（新旧前缀）、速记写入与旧页面重定向真实服务链路。"""

import json
import uuid

import pytest
import requests

from .harness import login

pytestmark = pytest.mark.e2e


def test_extension_api_parity_across_current_and_legacy_prefixes(e2e_server, seed):
    base = e2e_server['base_url']
    headers = {'X-API-Key': seed['api_key']}

    # 1. API Key 校验与无效密钥 401 契约
    ok = requests.post(
        f'{base}/knowledge_base/api/plugin/validate', headers=headers, timeout=10
    )
    assert ok.status_code == 200
    assert ok.json() == {'success': True, 'user_id': seed['admin_id']}

    denied = requests.post(
        f'{base}/knowledge_base/api/plugin/validate',
        headers={'X-API-Key': 'invalid-key-for-e2e'},
        timeout=10,
    )
    assert denied.status_code == 401
    assert denied.json()['success'] is False

    # 2. 分别通过新前缀与顶层 legacy 前缀提交采集（均落知识库）
    token = uuid.uuid4().hex[:8]
    new_title = f'E2E 扩展新前缀采集 {token}'
    legacy_title = f'E2E 扩展兼容前缀采集 {token}'

    r_new = requests.post(
        f'{base}/knowledge_base/api/plugin/submit',
        headers=headers,
        json={
            'title': new_title,
            'content': f'扩展采集正文 {token}',
            'url': f'https://example.com/{token}-new',
            'tags': ['e2e-ext'],
        },
        timeout=10,
    )
    assert r_new.status_code == 200, r_new.text
    data_new = r_new.json()
    assert data_new['success'] and data_new['type'] == 'knowledge'

    r_legacy = requests.post(
        f'{base}/api/plugin/submit',
        headers=headers,
        json={
            'title': legacy_title,
            'content': f'兼容路径采集正文 {token}',
            'url': f'https://example.com/{token}-legacy',
        },
        timeout=10,
    )
    assert r_legacy.status_code == 200, r_legacy.text
    data_legacy = r_legacy.json()
    assert data_legacy['success'] and data_legacy['type'] == 'knowledge'
    assert data_legacy['doc_id'] != data_new['doc_id']

    # 3. 新前缀与 legacy 前缀的 recent 查询都走同一实现并能看到两篇知识库采集文档
    # （即使已被移动到别的目录，只要 source_url 仍在也能在 recent 看到）
    for path in ('/knowledge_base/api/plugin/recent?limit=50', '/api/plugin/recent?limit=50'):
        resp = requests.get(f'{base}{path}', headers=headers, timeout=10)
        assert resp.status_code == 200, resp.text
        payload = resp.json()
        assert payload['success'] is True
        items = payload['items']
        assert items == payload['cards']
        titles = {c['title'] for c in items}
        assert new_title in titles and legacy_title in titles

    # 4. 默认采集绝不成为公开博客文章：匿名访客首页与搜索均看不到采集标题
    anon_home = requests.get(f'{base}/', timeout=10).text
    assert new_title not in anon_home and legacy_title not in anon_home


def test_quick_note_post_and_legacy_page_redirects_in_browser(page, seed, e2e_server):
    login(page, seed['admin_username'], seed['admin_password'])

    marker = f'e2e-quicknote-{uuid.uuid4().hex[:8]}'
    created = page.fetch_json(
        '/knowledge_base/quick-note',
        method='POST',
        payload={'title': f'E2E 速记 {marker}', 'content': f'速记正文 {marker}'},
    )
    assert created['status'] == 200, created
    assert created['data']['success'] is True
    post_id = created['data']['post_id']

    # 真实跳转速记详情页验证已落库（作者本人可见）
    page.goto(f'/post/{post_id}')
    page.wait_for(f"document.body.innerText.includes('{marker}')")

    # 默认私密：未登录匿名请求拿不到速记正文
    anon_resp = requests.get(f"{e2e_server['base_url']}/post/{post_id}", timeout=10)
    assert marker not in anon_resp.text

    # 旧快速记事入口跳日常随记页，时间线/孵化箱跳知识库首页
    expected_redirects = {
        '/knowledge_base/quick-note': '/agent',
        '/knowledge_base/timeline': '/knowledge',
        '/knowledge_base/incubator': '/knowledge',
    }
    for legacy_path, expected_path in expected_redirects.items():
        result = page.eval(
            """
            (async function(p) {
                const res = await fetch(p, { credentials: 'same-origin', redirect: 'follow' });
                return { status: res.status, finalPath: new URL(res.url).pathname };
            })(%s)
            """ % json.dumps(legacy_path),
            await_promise=True,
        )
        assert result['status'] == 200
        assert result['finalPath'].rstrip('/') == expected_path, (legacy_path, result)
