"""AI Base URL 的 SSRF 防护（url_guard）单元测试。

覆盖字面量 IP、域名解析后的私网地址、scheme/主机名校验以及
``AI_ALLOW_PRIVATE_BASE_URLS`` 开关。
"""

import socket

import pytest

from backend.ai_services import url_guard
from backend.ai_services.url_guard import UnsafeBaseUrlError, validate_ai_base_url


def _addrinfo(*ips, port=443):
    """构造 getaddrinfo 返回值。"""
    return [
        (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', (ip, port))
        for ip in ips
    ]


class TestLiteralAddresses:
    """字面量 IP 不经过 DNS，直接判定。"""

    @pytest.mark.parametrize('url', [
        'http://127.0.0.1:8080/v1',
        'http://10.0.0.5/v1',
        'http://192.168.1.10/v1',
        'http://172.16.0.1/v1',
        'http://169.254.169.254/latest/meta-data',
        'http://0.0.0.0/v1',
        'http://224.0.0.1/v1',
        'http://[::1]:8080/v1',
    ])
    def test_private_and_metadata_addresses_are_rejected(self, url):
        with pytest.raises(UnsafeBaseUrlError):
            validate_ai_base_url(url)

    @pytest.mark.parametrize('url', [
        'https://8.8.8.8/v1',
        'http://1.1.1.1:8080/v1',
    ])
    def test_public_ip_is_allowed(self, url):
        assert validate_ai_base_url(url) == url

    def test_link_local_is_rejected_even_when_private_allowed(self):
        with pytest.raises(UnsafeBaseUrlError):
            validate_ai_base_url('http://169.254.169.254/v1', allow_private=True)

    def test_loopback_is_allowed_when_private_allowed(self):
        url = 'http://127.0.0.1:11434/v1'

        assert validate_ai_base_url(url, allow_private=True) == url


class TestDomainResolution:
    """域名要先解析，再逐个校验解析结果。"""

    def test_public_domain_is_allowed(self, monkeypatch):
        monkeypatch.setattr(
            url_guard.socket, 'getaddrinfo', lambda *a, **k: _addrinfo('93.184.216.34')
        )

        assert validate_ai_base_url('https://example.com/v1') == 'https://example.com/v1'

    def test_domain_resolving_to_private_ip_is_rejected(self, monkeypatch):
        monkeypatch.setattr(
            url_guard.socket, 'getaddrinfo', lambda *a, **k: _addrinfo('10.0.0.7')
        )

        with pytest.raises(UnsafeBaseUrlError):
            validate_ai_base_url('https://example.com/v1')

    def test_one_private_answer_among_public_ones_is_rejected(self, monkeypatch):
        monkeypatch.setattr(
            url_guard.socket,
            'getaddrinfo',
            lambda *a, **k: _addrinfo('93.184.216.34', '127.0.0.1'),
        )

        with pytest.raises(UnsafeBaseUrlError):
            validate_ai_base_url('https://example.com/v1')

    def test_resolution_failure_is_rejected(self, monkeypatch):
        def _fail(*args, **kwargs):
            raise socket.gaierror('name or service not known')

        monkeypatch.setattr(url_guard.socket, 'getaddrinfo', _fail)

        with pytest.raises(UnsafeBaseUrlError):
            validate_ai_base_url('https://does-not-exist.invalid/v1')


class TestSchemeAndHost:

    @pytest.mark.parametrize('value', [None, ''])
    def test_empty_value_is_allowed(self, value):
        assert validate_ai_base_url(value) == value

    @pytest.mark.parametrize('url', [
        'ftp://example.com/v1',
        'file:///etc/passwd',
        'javascript:alert(1)',
        'https:///v1',
    ])
    def test_non_http_scheme_or_missing_host_is_rejected(self, url):
        with pytest.raises(UnsafeBaseUrlError):
            validate_ai_base_url(url)

    def test_surrounding_whitespace_is_tolerated(self):
        # 只要求不误判为非法；返回值保持调用方原样
        validate_ai_base_url('  https://8.8.8.8/v1  ')


class TestPrivateAllowedEnvironment:
    """通过环境变量放开自建内网模型。"""

    def test_env_flag_allows_private_address(self, monkeypatch):
        monkeypatch.setenv('AI_ALLOW_PRIVATE_BASE_URLS', 'true')

        assert validate_ai_base_url('http://10.0.0.5/v1') == 'http://10.0.0.5/v1'

    @pytest.mark.parametrize('value', ['0', 'false', 'no', ''])
    def test_env_flag_off_keeps_private_blocked(self, monkeypatch, value):
        monkeypatch.setenv('AI_ALLOW_PRIVATE_BASE_URLS', value)

        with pytest.raises(UnsafeBaseUrlError):
            validate_ai_base_url('http://10.0.0.5/v1')
