"""后台文章管理列表的返回链接工具。

供 admin / 文章详情等路由共享：保存最近一次筛选列表 URL，并在从详情页或
子页面返回时安全还原；严禁接受站外或协议相对地址，避免开放重定向。
"""

from flask import session, url_for


def _is_safe_admin_url(raw: str) -> bool:
    return (
        isinstance(raw, str)
        and raw.startswith('/admin')
        and not raw.startswith('//')
        and '\\' not in raw
        and '\r' not in raw
        and '\n' not in raw
    )


def safe_admin_back(raw, default=''):
    """校验用户传入的 back 参数，仅允许站内 /admin/ 子路径。"""
    if _is_safe_admin_url(raw) and raw.startswith('/admin/'):
        return raw
    return default


def admin_list_return_url(user_id, role, scope=None):
    """读取当前用户保存的文章管理筛选列表 URL；无记录时回退默认列表。"""
    if scope == 'trash':
        return url_for('admin.trash_list')
    key = f'admin_list_return:{user_id}:{role}'
    raw = session.get(key)
    if not _is_safe_admin_url(raw):
        return url_for('admin.admin_dashboard')
    return raw
