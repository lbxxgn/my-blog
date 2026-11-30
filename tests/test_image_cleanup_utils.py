"""图片清理公共工具（utils/image_cleanup）测试。

重点锁定本地路径解析（避免把真实存在的图片误判为缺失）、
外部 URL 检查、并发检查、缓存与报告输出。
"""

import datetime
import json
import sys
from types import SimpleNamespace

import pytest

from backend.utils import image_cleanup


class _FakeResponse:
    def __init__(self, status_code=200, content_type='image/png'):
        self.status_code = status_code
        self.headers = {'Content-Type': content_type}


@pytest.fixture
def fake_requests(monkeypatch):
    """用可编程的假 requests 模块替换外部请求。"""
    calls = {}
    module = SimpleNamespace()

    class _Timeout(Exception):
        pass

    class _RequestException(Exception):
        pass

    module.exceptions = SimpleNamespace(Timeout=_Timeout, RequestException=_RequestException)
    module.calls = calls

    def head(url, timeout=5, allow_redirects=True):
        calls['url'] = url
        calls['timeout'] = timeout
        calls['allow_redirects'] = allow_redirects
        handler = calls.get('handler')
        if handler:
            return handler(url)
        return _FakeResponse()

    module.head = head
    monkeypatch.setattr(image_cleanup, 'requests', module)
    return module


class TestLocalPathResolution:
    """本地路径必须同时兼容 /static/... 与历史 /uploads/... 写法。"""

    def test_static_prefixed_path_is_found(self):
        valid, error = image_cleanup.check_image_url('/static/icons/icon-192.png')

        assert valid is True
        assert error is None

    def test_legacy_uploads_path_is_found(self):
        valid, error = image_cleanup.check_image_url('/icons/icon-192.png')

        assert valid is True
        assert error is None

    def test_missing_file_is_reported(self):
        valid, error = image_cleanup.check_image_url('/static/uploads/images/definitely-missing.jpg')

        assert valid is False
        assert error == '文件不存在'

    def test_query_string_is_ignored(self):
        valid, _ = image_cleanup.check_image_url('/static/icons/icon-192.png?v=abc123')

        assert valid is True

    def test_path_traversal_stays_inside_static(self):
        valid, _ = image_cleanup.check_image_url('/static/../config.py')

        assert valid is False


class TestExternalUrlCheck:

    def test_valid_image_url(self, fake_requests):
        valid, error = image_cleanup.check_image_url('https://cdn.example.com/a.png')

        assert (valid, error) == (True, None)
        assert fake_requests.calls['url'] == 'https://cdn.example.com/a.png'
        assert fake_requests.calls['allow_redirects'] is True

    def test_non_image_content_type_is_rejected(self, fake_requests):
        fake_requests.calls['handler'] = lambda url: _FakeResponse(content_type='text/html')

        valid, error = image_cleanup.check_image_url('https://cdn.example.com/page')

        assert valid is False
        assert '不是图片类型' in error

    def test_http_error_is_reported(self, fake_requests):
        fake_requests.calls['handler'] = lambda url: _FakeResponse(status_code=404)

        valid, error = image_cleanup.check_image_url('https://cdn.example.com/missing.png')

        assert (valid, error) == (False, 'HTTP 404')

    def test_timeout_is_reported(self, fake_requests):
        def _timeout(url):
            raise fake_requests.exceptions.Timeout()

        fake_requests.calls['handler'] = _timeout

        valid, error = image_cleanup.check_image_url('https://slow.example.com/a.png')

        assert (valid, error) == (False, '请求超时')

    def test_network_error_is_reported(self, fake_requests):
        def _boom(url):
            raise fake_requests.exceptions.RequestException('dns failure')

        fake_requests.calls['handler'] = _boom

        valid, error = image_cleanup.check_image_url('https://broken.example.com/a.png')

        assert valid is False
        assert '网络错误' in error

    def test_requests_not_installed(self, monkeypatch):
        monkeypatch.setattr(image_cleanup, 'requests', None)

        valid, error = image_cleanup.check_image_url('https://cdn.example.com/a.png')

        assert valid is False
        assert 'requests 未安装' in error

    def test_external_check_can_be_disabled(self, fake_requests):
        valid, error = image_cleanup.check_image_url(
            'https://cdn.example.com/a.png', check_external=False
        )

        assert valid is False
        assert error == '不支持的URL格式'
        assert 'url' not in fake_requests.calls

    def test_unsupported_scheme(self):
        valid, error = image_cleanup.check_image_url('ftp://example.com/a.png')

        assert (valid, error) == (False, '不支持的URL格式')


class TestConcurrentChecks:

    def test_results_are_keyed_by_url(self, monkeypatch):
        monkeypatch.setattr(
            image_cleanup, 'check_image_url',
            lambda url, timeout=5: (url.endswith('.png'), None),
        )

        results = image_cleanup.check_image_urls_concurrent(
            ['/a.png', '/b.txt'], max_workers=2
        )

        assert results == {'/a.png': (True, None), '/b.txt': (False, None)}

    def test_exceptions_become_failed_results(self, monkeypatch):
        def _boom(url, timeout=5):
            raise RuntimeError('exploded')

        monkeypatch.setattr(image_cleanup, 'check_image_url', _boom)

        results = image_cleanup.check_image_urls_concurrent(['/a.png'])

        assert results['/a.png'][0] is False
        assert '检查异常' in results['/a.png'][1]


class TestUrlCheckCache:

    def test_set_get_save_and_reload(self, tmp_path):
        cache_file = tmp_path / 'cache.json'
        cache = image_cleanup.URLCheckCache(cache_file=str(cache_file))
        cache.set('/a.png', (True, None))
        cache.save()

        reloaded = image_cleanup.URLCheckCache(cache_file=str(cache_file))

        assert reloaded.get('/a.png') == [True, None]

    def test_expired_cache_is_ignored(self, tmp_path):
        cache_file = tmp_path / 'cache.json'
        old = (datetime.datetime.now() - datetime.timedelta(hours=48)).isoformat()
        cache_file.write_text(json.dumps({'timestamp': old, 'results': {'/a.png': [True, None]}}))

        cache = image_cleanup.URLCheckCache(cache_file=str(cache_file), cache_hours=24)

        assert cache.get('/a.png') is None

    @pytest.mark.parametrize('payload', ['{not json', '{}', '{"timestamp": "bad"}'])
    def test_corrupted_cache_falls_back_to_empty(self, tmp_path, payload):
        cache_file = tmp_path / 'cache.json'
        cache_file.write_text(payload)

        cache = image_cleanup.URLCheckCache(cache_file=str(cache_file))

        assert cache.cache == {}

    def test_save_failure_is_swallowed(self, tmp_path, capsys):
        cache = image_cleanup.URLCheckCache(cache_file=str(tmp_path / 'missing' / 'sub' / 'c.json'))
        cache.cache_file = tmp_path / 'a-directory'
        cache.cache_file.mkdir()

        cache.save()

        assert '保存缓存失败' in capsys.readouterr().out

    def test_clear_removes_file(self, tmp_path):
        cache_file = tmp_path / 'cache.json'
        cache = image_cleanup.URLCheckCache(cache_file=str(cache_file))
        cache.set('/a.png', (True, None))
        cache.save()

        cache.clear()

        assert cache.cache == {}
        assert not cache_file.exists()


class TestCachedUrlChecks:

    def test_cached_urls_skip_recheck(self, tmp_path, monkeypatch):
        cache_file = tmp_path / 'cache.json'
        cache_file.write_text(json.dumps({
            'timestamp': datetime.datetime.now().isoformat(),
            'results': {'/cached.png': [True, None]},
        }))
        original_cache_cls = image_cleanup.URLCheckCache
        monkeypatch.setattr(image_cleanup, 'URLCheckCache',
                            lambda **kwargs: original_cache_cls(cache_file=str(cache_file)))
        checked = []

        def _fake_concurrent(urls, timeout=5, max_workers=10):
            checked.extend(urls)
            return {url: (False, 'missing') for url in urls}

        monkeypatch.setattr(image_cleanup, 'check_image_urls_concurrent', _fake_concurrent)

        results = image_cleanup.check_image_urls_with_cache(['/cached.png', '/new.png'])

        assert checked == ['/new.png']
        assert results['/cached.png'] == [True, None]
        assert results['/new.png'] == (False, 'missing')

    def test_cache_can_be_disabled(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr(image_cleanup, 'check_image_urls_concurrent',
                            lambda urls, timeout=5, max_workers=10: {u: (True, None) for u in urls})

        results = image_cleanup.check_image_urls_with_cache(['/a.png'], use_cache=False)

        assert results == {'/a.png': (True, None)}
        assert '缓存' not in capsys.readouterr().out

    def test_progress_falls_back_when_tqdm_missing(self, monkeypatch, capsys):
        monkeypatch.setitem(sys.modules, 'tqdm', None)
        monkeypatch.setattr(image_cleanup, 'check_image_urls_with_cache',
                            lambda urls, timeout, max_workers, use_cache: {'/a.png': (True, None)})

        results = image_cleanup.check_image_urls_with_progress(['/a.png'])

        assert results == {'/a.png': (True, None)}
        assert '未安装tqdm' in capsys.readouterr().out

    def test_progress_disabled_delegates(self, monkeypatch):
        calls = {}
        monkeypatch.setattr(image_cleanup, 'check_image_urls_with_cache',
                            lambda urls, timeout, max_workers, use_cache: calls.update(
                                urls=urls, timeout=timeout) or {'/a.png': (True, None)})

        assert image_cleanup.check_image_urls_with_progress(['/a.png'], show_progress=False) == {
            '/a.png': (True, None)
        }
        assert calls['urls'] == ['/a.png']


class TestReport:

    def test_report_prints_counts_errors_and_details(self, capsys):
        image_cleanup.print_cleanup_report({
            'total_posts': 2,
            'total_images': 3,
            'invalid_images': 1,
            'errors': [{'post_id': 1, 'error': 'db locked'}],
            'details': [
                {'post_id': 7, 'title': 'Broken Post', 'invalid_count': 1,
                 'errors': [('/static/uploads/missing.jpg', '文件不存在')]},
            ],
        })

        out = capsys.readouterr().out
        assert '总文章数: 2' in out
        assert 'Broken Post' in out
        assert 'db locked' in out
        assert '文件不存在' in out

    def test_details_are_truncated_to_ten(self, capsys):
        details = [
            {'post_id': i, 'title': f'Post {i}', 'invalid_count': 1, 'errors': []}
            for i in range(12)
        ]

        image_cleanup.print_cleanup_report({'details': details})

        out = capsys.readouterr().out
        assert '还有 2 篇文章' in out
