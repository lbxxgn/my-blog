"""进程内短期缓存：供高频只读统计查询复用。

首页、分类/标签页、后台编辑器与后台列表都会反复查询「标签统计」「分类统计」
等变化不频繁、但需要关联 posts / post_tags 聚合的结果。默认在 20 秒 TTL 内复用，
在写路径（文章/分类/标签变更）调用 ``invalidate`` 主动失效。

测试环境（``TESTING=1``）默认禁用，避免测试直接执行 SQL 时读到陈旧缓存；
需要验证缓存行为的测试可设置 ``MODEL_CACHE_IN_TESTS=1`` 显式开启。
"""

import copy
import os
import threading
import time

__all__ = [
    'cached',
    'invalidate',
    'clear_all',
    'clear_model_caches',
    'cache_stats',
]

_STORE = {}
_LOCK = threading.RLock()
_MAX_ENTRIES = 512

# 命名空间：供写路径按范围失效
NS_TAGS = 'tags'
NS_CATEGORIES = 'categories'


def _ttl_seconds():
    try:
        return max(0.0, float(os.environ.get('MODEL_CACHE_TTL', '20')))
    except (TypeError, ValueError):
        return 20.0


def _enabled():
    if os.environ.get('MODEL_CACHE_DISABLED', '').lower() in ('1', 'true', 'yes'):
        return False
    if os.environ.get('TESTING') == '1' and os.environ.get('MODEL_CACHE_IN_TESTS', '').lower() not in ('1', 'true', 'yes'):
        return False
    return _ttl_seconds() > 0


def _current_db_key():
    from backend.config import DATABASE_URL
    return DATABASE_URL


def cached(namespace, key, loader, ttl=None):
    """缓存 ``loader()`` 的结果（列表/字典浅层结构），命中时返回副本避免调用方修改缓存。"""
    if not _enabled():
        return loader()

    cache_key = (namespace, _current_db_key(), key)
    now = time.monotonic()
    with _LOCK:
        entry = _STORE.get(cache_key)
        if entry is not None and entry[0] > now:
            return copy.deepcopy(entry[1])

    value = loader()
    expires_at = time.monotonic() + (_ttl_seconds() if ttl is None else ttl)
    with _LOCK:
        if len(_STORE) >= _MAX_ENTRIES:
            # 先清过期项；仍超限时直接清空，避免进程内缓存无限增长
            for k in [k for k, v in _STORE.items() if v[0] <= now]:
                _STORE.pop(k, None)
            if len(_STORE) >= _MAX_ENTRIES:
                _STORE.clear()
        _STORE[cache_key] = (expires_at, copy.deepcopy(value))
    return value


def invalidate(*namespaces):
    """失效指定命名空间的缓存；不传参数时清空全部。"""
    with _LOCK:
        if not namespaces:
            _STORE.clear()
            return
        ns_set = set(namespaces)
        for key in [k for k in _STORE if k[0] in ns_set]:
            _STORE.pop(key, None)


def clear_all():
    """清空所有模型层缓存（测试/维护使用）。"""
    with _LOCK:
        _STORE.clear()


def clear_model_caches():
    """``clear_all`` 的语义化别名（测试/维护使用）。"""
    clear_all()


def cache_stats():
    """返回当前缓存条目数与命名空间分布（诊断/测试使用）。"""
    now = time.monotonic()
    with _LOCK:
        alive = {k: v for k, v in _STORE.items() if v[0] > now}
        by_ns = {}
        for k in alive:
            by_ns[k[0]] = by_ns.get(k[0], 0) + 1
    return {'size': len(alive), 'namespaces': by_ns}


def invalidate_listing():
    """文章增删改后同时失效标签与分类统计缓存。"""
    invalidate(NS_TAGS, NS_CATEGORIES)
