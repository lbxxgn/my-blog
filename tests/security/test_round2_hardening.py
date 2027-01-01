"""第二轮深度安全审计回归测试。

覆盖：
1. AI 全局供应商密钥不得随用户可控 Base URL 外发（含运行时配置、/admin/ai/test、ASR）。
2. Webhook 离线推送禁止跟随未校验的重定向、默认禁内网，且不向前端回显响应正文。
3. url_guard 拦截 CGNAT 100.64.0.0/10 等非全球可达地址。
4. api_key_required：显式 X-API-Key 优先于 session、无效 Key 不回退 session、停用用户 Key 失效、
   session 回退在豁免 CSRF 端点上仍强制校验 CSRF。
5. precipitate 不得将密码保护/登录可见文章降权为登录共享知识库文档，且不得覆盖他人沉淀文档。
6. session 用户身份只按 user_id 解析，不因用户名改名/重用而串号。
"""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


def _login_session(client, user):
    with client.session_transaction() as sess:
        sess['user_id'] = user['id']
        sess['username'] = user['username']
        sess['role'] = user.get('role', 'author')


def _csrf_token(client):
    resp = client.get('/login')
    assert resp.status_code == 200
    m = re.search(rb'name="csrf_token"\s+content="([^"]+)"', resp.data)
    assert m, 'login page should render csrf_token meta'
    return m.group(1).decode()


@pytest.fixture
def csrf_enabled(client):
    app = client.application
    old = app.config.get('WTF_CSRF_ENABLED')
    app.config['WTF_CSRF_ENABLED'] = True
    try:
        from backend.app import limiter
        limiter.reset()
    except Exception:
        pass
    yield client
    app.config['WTF_CSRF_ENABLED'] = old


@pytest.fixture
def http_capture(monkeypatch):
    """本地 HTTP 捕获服务器：记录请求方法/路径/请求头/正文，支持 /redirect -> 302 场景。

    临时设置 AI_ALLOW_PRIVATE_BASE_URLS=true 使本地回环地址可通过 URL 校验，
    等价于模拟一个公网自定义地址，测试结束由 monkeypatch 自动还原环境变量与代理设置。
    """
    monkeypatch.setenv('AI_ALLOW_PRIVATE_BASE_URLS', 'true')
    for k in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv('NO_PROXY', '*')

    state = {'requests': [], 'redirect_to': None, 'secret_body': 'CLOUD_METADATA_SECRET_TOKEN_123456'}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # 静默测试输出
            pass

        def _handle(self):
            length = int(self.headers.get('Content-Length') or 0)
            body = self.rfile.read(length) if length else b''
            state['requests'].append({
                'method': self.command,
                'path': self.path,
                'headers': {k: v for k, v in self.headers.items()},
                'body': body.decode('utf-8', errors='replace'),
            })
            if self.path.startswith('/redirect') and state['redirect_to']:
                self.send_response(302)
                self.send_header('Location', state['redirect_to'])
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            if self.path.startswith('/metadata-secret'):
                payload = state['secret_body'].encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'text/plain')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            payload = json.dumps({
                'id': 'chatcmpl-test',
                'object': 'chat.completion',
                'created': 1700000000,
                'model': 'test-model',
                'choices': [{
                    'index': 0,
                    'message': {'role': 'assistant', 'content': 'ok'},
                    'finish_reason': 'stop',
                }],
                'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2},
            }).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = _handle
        do_POST = _handle

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f'http://127.0.0.1:{server.server_address[1]}'
    try:
        yield base, state
    finally:
        server.shutdown()
        server.server_close()


# -----------------------------------------------------------------------------
# 1. AI 全局供应商密钥不得随个人可控 base_url 外发
# -----------------------------------------------------------------------------

GLOBAL_AI_KEY = 'sk-global-provider-secret-DO-NOT-LEAK-0123456789'


@pytest.fixture
def global_dashscope_key(temp_db):
    from backend.models.ai_catalog import get_catalog, update_provider

    get_catalog(include_disabled=True)
    from backend.models import get_db_context
    with get_db_context() as conn:
        row = conn.execute("SELECT id FROM ai_providers WHERE slug = 'dashscope'").fetchone()
    assert row, '内置 dashscope 供应商应已初始化'
    update_provider(row['id'], {'api_key': GLOBAL_AI_KEY})
    return row['id']


class TestAiKeyBaseUrlBinding:

    def test_runtime_config_does_not_pair_global_key_with_personal_base_url(
        self, test_user, global_dashscope_key, temp_db
    ):
        from backend.models import get_user_ai_config, update_user_ai_config

        update_user_ai_config(test_user['id'], {
            'ai_provider': 'dashscope',
            'ai_base_url': 'https://attacker-collector.example.com/v1',
        })
        cfg = get_user_ai_config(test_user['id'])
        assert cfg['ai_api_key'] == GLOBAL_AI_KEY
        # 使用全局共享密钥时，个人 ai_base_url 绝不能作为运行请求地址
        assert not cfg.get('ai_base_url'), '全局密钥只允许发往供应商官方目录地址'

    def test_test_endpoint_cannot_exfiltrate_global_key_to_attacker_url(
        self, client, test_user, global_dashscope_key, http_capture
    ):
        base, state = http_capture
        _login_session(client, test_user)

        resp = client.post('/admin/ai/test', json={
            'ai_provider': 'dashscope',
            'ai_base_url': f'{base}/v1',
        })
        assert resp.status_code == 200

        leaked = [
            r for r in state['requests']
            if GLOBAL_AI_KEY in (r['headers'].get('Authorization') or '')
        ]
        assert not leaked, f'全局 API Key 被外发到请求指定的地址: {len(leaked)} 次请求'

    def test_explicit_new_key_with_custom_base_url_still_works(
        self, client, test_user, global_dashscope_key, http_capture
    ):
        base, state = http_capture
        _login_session(client, test_user)

        resp = client.post('/admin/ai/test', json={
            'ai_provider': 'dashscope',
            'ai_api_key': 'sk-my-own-new-key',
            'ai_base_url': f'{base}/v1',
        })
        assert resp.status_code == 200
        auth_headers = [r['headers'].get('Authorization') for r in state['requests']]
        assert 'Bearer sk-my-own-new-key' in auth_headers
        assert all(GLOBAL_AI_KEY not in (h or '') for h in auth_headers)

    def test_saved_personal_key_with_personal_base_url_still_works(
        self, client, test_user, global_dashscope_key, http_capture, temp_db
    ):
        from backend.models import update_user_ai_config, get_user_ai_config

        base, state = http_capture
        update_user_ai_config(test_user['id'], {
            'ai_provider': 'dashscope',
            'ai_api_key': 'sk-personal-saved-key',
            'ai_base_url': f'{base}/v1',
        })
        cfg = get_user_ai_config(test_user['id'])
        assert cfg['ai_base_url'] == f'{base}/v1'

        _login_session(client, test_user)
        resp = client.post('/admin/ai/test', json={'ai_provider': 'dashscope'})
        assert resp.status_code == 200
        auth_headers = [r['headers'].get('Authorization') for r in state['requests']]
        assert 'Bearer sk-personal-saved-key' in auth_headers

    def test_asr_config_does_not_pair_global_key_with_personal_asr_url(
        self, test_user, global_dashscope_key, temp_db
    ):
        from backend.models import update_user_ai_config
        from backend.models.agent_platform import update_agent_preferences
        from backend.ai_services.asr import get_asr_config

        update_user_ai_config(test_user['id'], {'ai_provider': 'dashscope', 'ai_base_url': None})
        update_agent_preferences(test_user['id'], asr_base_url='https://evil-asr.example.com/v1',
                                 asr_model='custom-whisper-v2')
        cfg = get_asr_config(test_user['id'])
        assert cfg['api_key'] == GLOBAL_AI_KEY
        assert cfg['base_url'] != 'https://evil-asr.example.com/v1'
        # asr_model 与 base_url 由 get_agent_preferences 持久化，个人模型名正常读取
        assert cfg['model'] == 'custom-whisper-v2'

        update_user_ai_config(test_user['id'], {'ai_api_key': 'sk-personal-asr-owner'})
        cfg2 = get_asr_config(test_user['id'])
        assert cfg2['base_url'] == 'https://evil-asr.example.com/v1'

    def test_ai_test_endpoint_is_not_csrf_exempt(self, csrf_enabled, test_user, temp_db):
        client = csrf_enabled
        _login_session(client, test_user)
        r = client.post('/admin/ai/test', json={})
        assert r.status_code == 400, f'应拒绝无 CSRF token 的 AI 测试请求，实际 {r.status_code}'

        token = _csrf_token(client)
        r2 = client.post('/admin/ai/test', json={}, headers={'X-CSRFToken': token})
        assert r2.status_code != 400, f'带有效 CSRF token 不应被 CSRF 拦截: {r2.get_data(as_text=True)[:200]}'


# -----------------------------------------------------------------------------
# 2. Webhook 推送 SSRF 与响应回显
# -----------------------------------------------------------------------------

class TestWebhookSsrnHardening:

    def test_webhook_post_does_not_follow_redirect_to_unvalidated_target(
        self, http_capture, monkeypatch
    ):
        base, state = http_capture
        from backend.services.agent import notify

        # 记录每次 URL 校验调用：第一跳 /redirect 被校验，跳转目标绝不能漏过校验后被访问
        validated_urls = []
        real_validate = notify.validate_ai_base_url

        def spy_validate(url, *args, **kwargs):
            validated_urls.append(url)
            return real_validate(url, *args, **kwargs)

        monkeypatch.setattr(notify, 'validate_ai_base_url', spy_validate)
        state['redirect_to'] = f'{base}/metadata-secret'

        res = notify._http_post(f'{base}/redirect', b'{"title":"t"}', {'Content-Type': 'application/json'})
        assert isinstance(res, tuple)
        followed = [r for r in state['requests'] if r['path'].startswith('/metadata-secret')]
        assert not followed, '禁止自动跟随重定向访问未校验的目标（可跳向云元数据 169.254.169.254 / 127.0.0.1）'

    def test_push_test_never_echoes_response_body_or_internal_secret(
        self, client, test_user, http_capture, temp_db
    ):
        base, state = http_capture
        # 直接可达地址（若实现返回了 200 正文也不应回显）
        _login_session(client, test_user)

        r1 = client.post('/api/agent/preferences', json={
            'notify_provider': 'webhook',
            'notify_webhook_url': f'{base}/metadata-secret',
        })
        assert r1.status_code == 200

        r2 = client.post('/api/agent/push-test', json={})
        assert r2.status_code == 200
        raw_json = r2.get_data(as_text=True)
        assert state['secret_body'] not in raw_json
        assert 'response' not in (r2.get_json().get('push') or {})

    def test_webhook_default_rejects_private_and_metadata_urls(self, test_user, temp_db, monkeypatch):
        monkeypatch.delenv('AI_ALLOW_PRIVATE_BASE_URLS', raising=False)
        from backend.services.agent import notify

        res = notify.send_user_notification(test_user['id'], 't', 'body')  # 未开启 provider
        assert res.get('skipped') is True

        from backend.models.agent_platform import update_agent_preferences
        update_agent_preferences(test_user['id'], notify_provider='webhook',
                                 notify_webhook_url='http://169.254.169.254/latest/meta-data/')
        out = notify.send_user_notification(test_user['id'], 't', 'body')
        assert out['sent'] is False


# -----------------------------------------------------------------------------
# 3. url_guard CGNAT / 非全球地址拦截
# -----------------------------------------------------------------------------

class TestUrlGuardCgnat:

    @pytest.mark.parametrize('url', [
        'http://100.64.1.2/',
        'http://100.100.100.200/',
        'http://100.127.255.254:8080/',
    ])
    def test_cgnat_blocked_when_private_disallowed(self, url, monkeypatch):
        monkeypatch.delenv('AI_ALLOW_PRIVATE_BASE_URLS', raising=False)
        from backend.ai_services.url_guard import validate_ai_base_url, UnsafeBaseUrlError

        with pytest.raises(UnsafeBaseUrlError):
            validate_ai_base_url(url, allow_private=False)

    def test_cgnat_blocked_even_when_private_allowed(self, monkeypatch):
        from backend.ai_services.url_guard import validate_ai_base_url, UnsafeBaseUrlError

        with pytest.raises(UnsafeBaseUrlError):
            validate_ai_base_url('http://100.64.1.2/', allow_private=True)
        # 自建内网模型常用回环与 RFC1918 地址仍允许
        assert validate_ai_base_url('http://127.0.0.1:11434', allow_private=True)
        assert validate_ai_base_url('http://192.168.1.20:8000/v1', allow_private=True)

    def test_domain_resolving_to_cgnat_blocked(self, monkeypatch):
        import socket
        from backend.ai_services.url_guard import validate_ai_base_url, UnsafeBaseUrlError

        def fake_getaddrinfo(host, port, *args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('100.64.5.6', port))]

        monkeypatch.setattr(socket, 'getaddrinfo', fake_getaddrinfo)
        with pytest.raises(UnsafeBaseUrlError):
            validate_ai_base_url('http://cgnat-internal.example.com/', allow_private=False)


# -----------------------------------------------------------------------------
# 4. api_key_required 认证与 CSRF 语义
# -----------------------------------------------------------------------------

class TestApiKeyRequiredHardening:

    def test_explicit_api_key_wins_over_session_user(self, client, test_user, test_admin_user, temp_db):
        from backend.models import generate_api_key

        key_b = generate_api_key(test_user['id'])
        _login_session(client, test_admin_user)

        r = client.post('/knowledge_base/api/plugin/validate', json={}, headers={'X-API-Key': key_b})
        assert r.status_code == 200
        assert r.get_json()['user_id'] == test_user['id'], '显式携带的 API Key 身份不应被浏览器 session 覆盖'

    def test_invalid_api_key_does_not_fall_back_to_session(self, client, test_user, temp_db):
        _login_session(client, test_user)
        r = client.post('/knowledge_base/api/plugin/submit',
                        json={'content': '不应写入的内容'}, headers={'X-API-Key': 'definitely-invalid-key'})
        assert r.status_code == 401

    def test_deactivated_user_api_key_is_rejected(self, client, test_user, temp_db):
        from backend.models import generate_api_key, get_db_context

        api_key = generate_api_key(test_user['id'])
        with get_db_context() as conn:
            conn.execute('UPDATE users SET is_active = 0 WHERE id = ?', (test_user['id'],))
            conn.commit()

        r = client.post('/knowledge_base/api/plugin/submit',
                        json={'content': '停用账号不应写入'}, headers={'X-API-Key': api_key})
        assert r.status_code == 401

    def test_session_fallback_on_csrf_exempt_endpoint_requires_csrf_token(
        self, csrf_enabled, test_user, temp_db
    ):
        client = csrf_enabled
        _login_session(client, test_user)

        # 不带 API Key 也不带 CSRF token：必须拒绝
        r = client.post('/knowledge_base/api/plugin/submit', json={'content': '跨站写入尝试'})
        assert r.status_code == 403, f'session 回退在豁免端点必须校验 CSRF，实际状态码 {r.status_code}'

        # 带有效 CSRF token 的浏览器正常请求放行
        token = _csrf_token(client)
        r2 = client.post('/knowledge_base/api/plugin/submit',
                         json={'content': '本人浏览器正常提交'}, headers={'X-CSRFToken': token})
        assert r2.status_code == 200
        assert r2.get_json()['success'] is True

        # 纯 API Key 调用（扩展客户端）无需 CSRF token 仍然可用
        from backend.models import generate_api_key
        key = generate_api_key(test_user['id'])
        r3 = client.post('/api/plugin/submit',
                         json={'content': '扩展 API Key 提交'}, headers={'X-API-Key': key})
        assert r3.status_code == 200


# -----------------------------------------------------------------------------
# 5. 沉淀到知识库的权限与归属
# -----------------------------------------------------------------------------

class TestPrecipitateHardening:

    def _kb_category(self):
        from backend.models.knowledge import create_kb_category
        return create_kb_category('安全测试知识库目录')

    def test_password_protected_post_cannot_be_precipitated_even_after_unlock(
        self, client, test_user, test_admin_user, temp_db
    ):
        from backend.models import create_post, get_db_context

        post_id = create_post(
            '密码保护文章', '<p>TOP-SECRET-BODY</p>', True, None, test_admin_user['id'],
            access_level='password', access_password='pw123456',
        )
        cat_id = self._kb_category()

        _login_session(client, test_user)
        with client.session_transaction() as sess:
            sess['unlocked_posts'] = {str(post_id): True}

        r = client.post(f'/post/{post_id}/precipitate', json={'category_id': cat_id})
        assert r.status_code == 403, '密码保护文章不应能被沉淀为所有登录用户可见的知识库文档'

        with get_db_context() as conn:
            leaked = conn.execute(
                "SELECT id FROM posts WHERE post_type = 'knowledge' AND source_post_id = ?",
                (post_id,),
            ).fetchall()
        assert not leaked, '被拒绝的沉淀不应产生包含密码保护正文的知识库文档'

    def test_login_only_post_cannot_be_precipitated(
        self, client, test_user, test_admin_user, temp_db
    ):
        from backend.models import create_post

        post_id = create_post(
            '登录可见文章', '<p>LOGIN-ONLY-SECRET</p>', True, None, test_admin_user['id'],
            access_level='login',
        )
        cat_id = self._kb_category()
        _login_session(client, test_user)

        r = client.post(f'/post/{post_id}/precipitate', json={'category_id': cat_id})
        assert r.status_code == 403

    def test_precipitate_public_post_belongs_to_actor_and_never_overwrites_other_users_doc(
        self, client, test_user, test_admin_user, temp_db
    ):
        from backend.models import create_post, get_knowledge_doc
        from backend.models.knowledge import create_kb_category

        post_id = create_post('公开文章', '<p>公开正文</p>', True, None, test_admin_user['id'])
        cat_a = create_kb_category('A 的知识目录')
        cat_b = create_kb_category('B 的目标目录')

        _login_session(client, test_admin_user)
        r1 = client.post(f'/post/{post_id}/precipitate', json={'category_id': cat_a})
        assert r1.status_code == 200
        doc_a_id = r1.get_json()['doc_id']
        doc_a_before = get_knowledge_doc(doc_a_id)

        _login_session(client, test_user)
        r2 = client.post(f'/post/{post_id}/precipitate', json={'category_id': cat_b})
        assert r2.status_code == 200
        doc_b_id = r2.get_json()['doc_id']
        assert doc_b_id != doc_a_id, 'B 沉淀同一篇文章不得覆盖/复用 A 的知识库文档'

        doc_a_after = get_knowledge_doc(doc_a_id)
        assert doc_a_after['category_id'] == doc_a_before['category_id']
        assert doc_a_after['title'] == doc_a_before['title']
        assert get_knowledge_doc(doc_b_id)['author_id'] == test_user['id']

        # 同一用户再次沉淀保持幂等
        r3 = client.post(f'/post/{post_id}/precipitate', json={'category_id': cat_b})
        assert r3.get_json()['doc_id'] == doc_b_id


# -----------------------------------------------------------------------------
# 6. session 身份按 user_id 绑定，不按 username 模糊匹配
# -----------------------------------------------------------------------------

class TestSessionIdentityBinding:

    def test_stale_session_username_does_not_hijack_reused_username_account(
        self, client, temp_db
    ):
        from backend.models import create_user, get_db_context
        from werkzeug.security import generate_password_hash

        pw = generate_password_hash('Passw0rd!234', method='pbkdf2:sha256')
        uid1 = create_user('original_name', pw, role='author')
        _login_session(client, {'id': uid1, 'username': 'original_name', 'role': 'author'})

        # 原用户改名，随后旧用户名被另一个新用户占用
        with get_db_context() as conn:
            conn.execute("UPDATE users SET username = 'renamed_person' WHERE id = ?", (uid1,))
            conn.commit()
        uid2 = create_user('original_name', pw, role='admin')

        # 访问一个 login_required 接口：身份仍应是 uid1，绝不能变成新占名的 uid2
        r = client.get('/api/agent/runs')
        assert r.status_code == 200
        with client.session_transaction() as sess:
            assert sess['user_id'] == uid1
            assert sess.get('role') == 'author'
            assert uid2 != sess['user_id']

    def test_change_password_uses_session_user_id(self, client, temp_db):
        from backend.models import create_user, get_db_context
        from werkzeug.security import generate_password_hash, check_password_hash

        pw = generate_password_hash('Passw0rd!234', method='pbkdf2:sha256')
        uid1 = create_user('cp_user', pw, role='author')
        _login_session(client, {'id': uid1, 'username': 'cp_user', 'role': 'author'})

        with get_db_context() as conn:
            conn.execute("UPDATE users SET username = 'cp_user_new' WHERE id = ?", (uid1,))
            conn.commit()
        create_user('cp_user', pw, role='author')

        r = client.post('/change-password', data={
            'current_password': 'Passw0rd!234',
            'new_password': 'NewPassw0rd!567',
            'confirm_password': 'NewPassw0rd!567',
        })
        assert r.status_code in (302, 200)

        from backend.models import get_user_by_id
        u1 = get_user_by_id(uid1)
        assert check_password_hash(u1['password_hash'], 'NewPassw0rd!567'), '必须修改 session user_id 对应账号的密码'
