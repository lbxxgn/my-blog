"""Jinja2 静态资源助手（template_helpers）测试。"""

from types import SimpleNamespace

from flask import Flask

from backend.utils.template_helpers import (
    register_template_helpers,
    static_file,
    static_file_with_integrity,
)


def _app(with_asset_manager=False):
    app = Flask(__name__)
    if with_asset_manager:
        app.asset_manager = SimpleNamespace(
            manifest={'css/style.css': {'hash': 'abc123'}},
            get_integrity=lambda filename: 'sha384-integrity' if filename == 'css/style.css' else None,
        )
    return app


class TestStaticFileWithoutAssetManager:
    """没有 asset_manager 时退化为普通 url_for。"""

    def test_returns_plain_static_url(self):
        with _app().test_request_context('/'):
            assert static_file('css/style.css') == '/static/css/style.css'

    def test_integrity_is_none(self):
        with _app().test_request_context('/'):
            info = static_file_with_integrity('css/style.css')

        assert info == {'url': '/static/css/style.css', 'integrity': None}


class TestStaticFileWithAssetManager:

    def test_known_asset_gets_version_query(self):
        with _app(with_asset_manager=True).test_request_context('/'):
            assert static_file('css/style.css') == '/static/css/style.css?v=abc123'

    def test_unknown_asset_has_no_version(self):
        with _app(with_asset_manager=True).test_request_context('/'):
            assert static_file('js/unknown.js') == '/static/js/unknown.js'

    def test_integrity_and_version_are_returned(self):
        with _app(with_asset_manager=True).test_request_context('/'):
            info = static_file_with_integrity('css/style.css')

        assert info == {
            'url': '/static/css/style.css?v=abc123',
            'integrity': 'sha384-integrity',
        }

    def test_known_file_without_integrity(self):
        app = _app(with_asset_manager=True)
        app.asset_manager.get_integrity = lambda filename: None

        with app.test_request_context('/'):
            info = static_file_with_integrity('css/style.css')

        assert info['integrity'] is None
        assert info['url'].endswith('?v=abc123')


def test_register_template_helpers_adds_globals():
    app = _app()

    register_template_helpers(app)

    assert app.jinja_env.globals['static_file'] is static_file
    assert app.jinja_env.globals['static_file_with_integrity'] is static_file_with_integrity
