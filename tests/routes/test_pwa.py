"""PWA / Service Worker / iOS 图标 / 卡片 API 相关测试"""

import json
from pathlib import Path

PROJECT_ROOT = next(p for p in Path(__file__).resolve().parents if (p / 'pyproject.toml').is_file())


def _login(client, user):
    client.post('/login', data={
        'username': user['username'],
        'password': user['password']
    })


class TestApiCreateCard:
    """POST /knowledge_base/api/cards"""

    def test_requires_login(self, client):
        """未登录返回 401（JSON 请求）"""
        response = client.post('/knowledge_base/api/cards',
                               data=json.dumps({'title': 't', 'content': 'c'}),
                               content_type='application/json')
        assert response.status_code == 401

    def test_create_card_success(self, client, test_user):
        """建卡成功 201，source='share'、status='idea'、归属当前用户"""
        _login(client, test_user)
        response = client.post('/knowledge_base/api/cards',
                               data=json.dumps({
                                   'title': '分享来的灵感',
                                   'content': '一些内容',
                                   'source_url': 'https://example.com'
                               }),
                               content_type='application/json')
        assert response.status_code == 201
        data = response.get_json()
        assert data['success'] is True
        assert 'id' in data

        from backend.models import get_card_by_id
        card = get_card_by_id(data['id'])
        assert card['source'] == 'share'
        assert card['status'] == 'idea'
        assert card['user_id'] == test_user['id']
        assert card['title'] == '分享来的灵感'

    def test_missing_content_400(self, client, test_user):
        """缺 content 返回 400"""
        _login(client, test_user)
        response = client.post('/knowledge_base/api/cards',
                               data=json.dumps({'title': 't'}),
                               content_type='application/json')
        assert response.status_code == 400


class TestServiceWorker:
    """最小 service worker"""

    def test_sw_js_exists_and_has_fetch_listener(self):
        sw = (PROJECT_ROOT / 'static' / 'sw.js').read_text()
        assert "addEventListener('fetch'" in sw or 'addEventListener("fetch"' in sw

    def test_sw_js_served_at_root(self, client, test_user):
        """sw.js 以根路径可访问"""
        _login(client, test_user)
        response = client.get('/sw.js')
        assert response.status_code == 200
        assert 'fetch' in response.get_data(as_text=True)

    def test_base_html_registers_sw(self):
        # 模板里已无内联脚本：base.html 只负责加载 base.js，注册逻辑在 base.js 内
        base = (PROJECT_ROOT / 'templates' / 'base.html').read_text()
        assert 'js/base.js' in base
        script = (PROJECT_ROOT / 'static' / 'js' / 'base.js').read_text()
        assert 'serviceWorker' in script
        assert '/sw.js' in script
        assert 'register' in script


class TestAppleTouchIcon:
    """iOS 主屏图标根路径兜底"""

    def test_apple_touch_icon_served_at_root(self, client):
        response = client.get('/apple-touch-icon.png')
        assert response.status_code == 200
        assert response.headers['Content-Type'] == 'image/png'

    def test_apple_touch_icon_precomposed_alias(self, client):
        response = client.get('/apple-touch-icon-precomposed.png')
        assert response.status_code == 200

    def test_base_html_declares_apple_touch_icon(self):
        base = (PROJECT_ROOT / 'templates' / 'base.html').read_text()
        assert 'apple-touch-icon' in base


class TestIos27Adaptation:
    """iOS 27 / Safari 27：主屏 Web App 主题色、manifest、离线页。"""

    def test_manifest_has_scope_and_language(self, client):
        response = client.get('/site.webmanifest')
        assert response.status_code == 200
        manifest = json.loads(response.get_data(as_text=True))
        assert manifest['id'] == '/'
        assert manifest['scope'] == '/'
        assert manifest['lang'] == 'zh-CN'
        assert manifest['display'] == 'standalone'
        assert manifest['theme_color'] == '#edf3f8'

    def test_base_html_theme_color_and_status_bar(self):
        base = (PROJECT_ROOT / 'templates' / 'base.html').read_text()
        assert 'name="theme-color"' in base
        # 保留 default：black-translucent 会把状态栏图标固定成白色，浅色主题下不可读
        assert 'apple-mobile-web-app-status-bar-style" content="default"' in base
        assert 'mobile-web-app-capable' in base

    def test_theme_init_syncs_theme_color(self):
        script = (PROJECT_ROOT / 'static' / 'js' / 'theme-init.js').read_text()
        assert 'syncThemeColor' in script
        assert '#0b1220' in script

    def test_offline_page_is_self_contained(self, client):
        response = client.get('/offline')
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert '现在处于离线状态' in html
        # 离线页不能依赖外部 CSS/JS，否则断网时样式会丢
        assert '/static/css/' not in html
        assert 'rel="stylesheet"' not in html

    def test_service_worker_has_offline_fallback_and_static_routing(self):
        sw = (PROJECT_ROOT / 'static' / 'sw.js').read_text()
        assert "OFFLINE_URL = '/offline'" in sw
        assert 'handleNavigation' in sw
        assert 'addRoutes' in sw
        assert 'respondWith(handleNavigation' in sw

    def test_post_page_offers_native_share(self):
        post = (PROJECT_ROOT / 'templates' / 'post.html').read_text()
        share = (PROJECT_ROOT / 'static' / 'js' / 'share.js').read_text()
        assert 'share-btn native' in post
        assert 'navigator.share' in share
