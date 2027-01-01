"""
AI Base URL 安全校验

用户可在后台填写自定义 OpenAI 兼容服务的 Base URL，或测试请求中携带
任意 URL。若不做校验，攻击者可借此让服务器向内网/云元数据地址发起请求
（SSRF）。这里统一校验 scheme、主机名与解析后的 IP。

默认禁止私网/回环/链路本地/保留地址；如需接入自建内网模型服务，可设置
环境变量 AI_ALLOW_PRIVATE_BASE_URLS=true 放开私网与回环（链路本地与云元
数据地址始终禁止）。
"""

import ipaddress
import os
import socket
from urllib.parse import urlsplit


class UnsafeBaseUrlError(ValueError):
    """Base URL 不安全（SSRF 防护命中）"""


def _allow_private():
    return os.environ.get('AI_ALLOW_PRIVATE_BASE_URLS', '').lower() in ('true', '1', 'yes')


# RFC 6598 运营商级 NAT 共享地址段：常被 Tailscale 组网及云厂商内部服务/元数据使用。
# Python 的 ipaddress 对其 is_private=False、is_global=False，单纯黑名单 is_private 会漏放。
_CGNAT_NETWORK = ipaddress.ip_network('100.64.0.0/10')


def _is_blocked_ip(ip, allow_private):
    # IPv4 映射的 IPv6 地址（如 ::ffff:127.0.0.1）统一按内嵌 IPv4 复查
    mapped = getattr(ip, 'ipv4_mapped', None)
    if mapped is not None:
        ip = mapped

    # 链路本地（含云元数据 169.254.169.254）、未指定地址、组播、CGNAT 共享地址段始终禁止
    if (
        ip.is_link_local
        or ip.is_unspecified
        or ip.is_multicast
        or (ip.version == 4 and ip in _CGNAT_NETWORK)
    ):
        return True
    if allow_private:
        # 仅放开 RFC1918 私网与回环（自建内网模型场景），其余保留地址仍拒绝
        return not (ip.is_private or ip.is_loopback)
    # 默认仅允许全球单播可达地址（同时排除私网、回环、保留文档段、基准测试段等非公网地址）
    return not ip.is_global


def validate_ai_base_url(base_url, allow_private=None):
    """校验 Base URL；不安全时抛出 UnsafeBaseUrlError，合法则原样返回。"""
    if not base_url:
        return base_url

    if allow_private is None:
        allow_private = _allow_private()

    parts = urlsplit(str(base_url).strip())
    if parts.scheme not in ('http', 'https'):
        raise UnsafeBaseUrlError('Base URL 必须使用 http 或 https')
    if not parts.hostname:
        raise UnsafeBaseUrlError('Base URL 缺少主机名')

    host = parts.hostname

    # 字面量 IP
    try:
        ip = ipaddress.ip_address(host)
        if _is_blocked_ip(ip, allow_private):
            raise UnsafeBaseUrlError('Base URL 指向内网/保留地址，已拒绝')
        return base_url
    except ValueError:
        pass

    # 域名：解析后逐个校验，防止 DNS 指向内网
    try:
        infos = socket.getaddrinfo(
            host,
            parts.port or (443 if parts.scheme == 'https' else 80),
            proto=socket.IPPROTO_TCP,
        )
    except socket.gaierror as exc:
        raise UnsafeBaseUrlError(f'无法解析 Base URL 主机名: {host}') from exc

    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if _is_blocked_ip(ip, allow_private):
            raise UnsafeBaseUrlError('Base URL 解析到内网/保留地址，已拒绝')

    return base_url
