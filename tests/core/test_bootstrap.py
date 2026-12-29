"""装配层回归测试：端点配置表必须与实际注册的视图一致。"""

from flask import Flask, abort

from backend.app import app
from backend.bootstrap.errors import register_error_handlers
from backend.bootstrap.security import CSRF_EXEMPT_ENDPOINTS, ROUTE_LIMITS


def _limited_app():
    app = Flask(__name__)
    app.config['DEBUG'] = False
    register_error_handlers(app)

    @app.route('/limited', methods=['GET', 'POST'])
    def limited():
        abort(429)

    return app


def test_rate_limit_error_returns_json_for_json_request():
    """限流命中时 JSON 调用应拿到 JSON 错误，而不是 Werkzeug 的 HTML 页。"""
    response = _limited_app().test_client().post('/limited', json={})

    assert response.status_code == 429
    assert response.is_json
    body = response.get_json()
    assert body['success'] is False
    assert '频繁' in body['error']


def test_csrf_exempt_endpoints_exist():
    missing = [ep for ep in CSRF_EXEMPT_ENDPOINTS if ep not in app.view_functions]
    assert missing == []


def test_rate_limit_endpoints_exist():
    missing = [ep for ep in ROUTE_LIMITS if ep not in app.view_functions]
    assert missing == []


def test_rate_limit_view_functions_are_wrapped():
    """限流在启动时套在视图函数上；表里漏写的端点不会被静默忽略。"""
    unwrapped = [
        endpoint for endpoint in ROUTE_LIMITS
        if not hasattr(app.view_functions[endpoint], '__wrapped__')
    ]
    assert unwrapped == []
