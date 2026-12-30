"""
知识库功能测试
测试知识库卡片管理、浏览器扩展API、AI辅助功能
"""

import pytest
import json


@pytest.mark.usefixtures("client", "test_admin_user")
class TestKnowledgeBaseAPI:
    """知识库API测试"""

    def test_timeline_view(self, client, test_admin_user):
        """测试时间线视图（已重定向到新知识库空间）"""
        client.post('/login', data={
            'username': test_admin_user['username'],
            'password': test_admin_user['password']
        })

        response = client.get('/knowledge_base/timeline')
        assert response.status_code == 302
        assert '/knowledge' in response.headers.get('Location', '')

    def test_quick_note(self, client, test_admin_user):
        """测试快速记事（GET 已重定向到新知识库空间）"""
        client.post('/login', data={
            'username': test_admin_user['username'],
            'password': test_admin_user['password']
        })

        # 获取快速记事页面（已重定向）
        response = client.get('/knowledge_base/quick-note')
        assert response.status_code == 302
        assert '/agent' in response.headers.get('Location', '')

    def test_incubator_view(self, client, test_admin_user):
        """测试孵化器视图（已重定向到新知识库空间）"""
        client.post('/login', data={
            'username': test_admin_user['username'],
            'password': test_admin_user['password']
        })

        response = client.get('/knowledge_base/incubator')
        assert response.status_code == 302
        assert '/knowledge' in response.headers.get('Location', '')


@pytest.mark.usefixtures("client", "test_admin_user")
class TestBrowserExtensionAPI:
    """浏览器扩展API测试"""

    def test_submit_card(self, client, test_admin_user):
        """测试提交卡片"""
        client.post('/login', data={
            'username': test_admin_user['username'],
            'password': test_admin_user['password']
        })

        card_data = {
            'content': 'Card content from browser extension',
            'url': 'https://example.com/article',
            'title': 'Example Article'
        }

        response = client.post('/api/plugin/submit',
            data=json.dumps(card_data),
            content_type='application/json')

        assert response.status_code == 200
        data = response.get_json()
        assert data.get('success') is True

