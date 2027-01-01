"""
权限装饰器模块
提供基于角色的访问控制装饰器
"""
from functools import wraps
from flask import session, flash, redirect, url_for, request
from backend.models import get_user_by_id, get_post_by_id


def _load_session_user():
    """从数据库按 user_id 加载当前 session 用户，并把角色等可变字段同步回 session。

    只按不可变的 user_id 定位账号：若用户改名后旧 username 被新账号占用，
    旧 session 绝不能被映射到新账号上。
    """
    if session.get('user_id') is None:
        return None
    user = get_user_by_id(session.get('user_id'))
    if user:
        session['user_id'] = user['id']
        session['username'] = user['username']
        session['display_name'] = user.get('display_name') or user['username']
        session['role'] = user.get('role') or 'author'
    return user


def login_required(f):
    """要求用户登录的装饰器"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        user = _load_session_user()
        if session.get('user_id') is None or not user or not user.get('is_active', 1):
            if session.get('user_id') is not None:
                session.clear()
            # AJAX/JSON 请求返回 401，由前端统一提示并跳转登录
            if (request.is_json or request.path.startswith('/api/')
                    or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
                    or request.accept_mimetypes.best == 'application/json'):
                from flask import jsonify
                return jsonify({'success': False, 'error': '登录已过期，请重新登录'}), 401
            flash('请先登录', 'warning')
            return redirect(url_for('auth.login', next=request.url))
        return f(*args, **kwargs)
    return decorated_function


def api_key_required(f):
    """
    API 密钥认证装饰器（用于在全局豁免 CSRF 的跨端 API）。

    - 显式携带 X-API-Key：只按 API Key 认证（不被 session 覆盖，也不回退 session），
      同时校验 Key 所属用户存在且未被停用；
    - 未携带 X-API-Key：回退已登录 session，但必须通过 CSRF 校验
      （这些路由本身豁免了全局 CSRF，不能允许无 token 的跨站 session 写入）。

    认证失败返回 401/403 JSON。
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        from flask import current_app, g, jsonify

        api_key = request.headers.get('X-API-Key')
        if api_key:
            from backend.models import get_user_by_id, validate_api_key

            user_id = validate_api_key(api_key)
            if not user_id:
                return jsonify({'success': False, 'error': 'Invalid or missing API key'}), 401
            user = get_user_by_id(user_id)
            if not user or not user.get('is_active', 1):
                return jsonify({'success': False, 'error': 'Invalid or missing API key'}), 401
            g.user_id = user['id']
            return f(*args, **kwargs)

        if session.get('user_id') is not None:
            user = _load_session_user()
            if not user or not user.get('is_active', 1):
                session.clear()
                return jsonify({'success': False, 'error': '登录已过期，请重新登录'}), 401

            csrf_methods = current_app.config.get('WTF_CSRF_METHODS', {'POST', 'PUT', 'PATCH', 'DELETE'})
            if current_app.config.get('WTF_CSRF_ENABLED', True) and request.method in csrf_methods:
                from flask_wtf.csrf import validate_csrf
                from wtforms.validators import ValidationError

                csrf = current_app.extensions.get('csrf')
                token = csrf._get_csrf_token() if csrf is not None else (
                    request.form.get('csrf_token')
                    or request.headers.get('X-CSRFToken')
                    or request.headers.get('X-CSRF-Token')
                )
                try:
                    validate_csrf(token)
                except ValidationError:
                    return jsonify({'success': False, 'error': 'CSRF token missing or invalid'}), 403

            g.user_id = user['id']
            return f(*args, **kwargs)

        return jsonify({'success': False, 'error': 'Invalid or missing API key'}), 401

    return decorated_function


def role_required(*allowed_roles):
    """
    要求特定角色的装饰器

    用法:
        @role_required('admin', 'editor')
        def some_admin_function():
            pass
    """
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if session.get('user_id') is None:
                flash('请先登录', 'warning')
                return redirect(url_for('auth.login', next=request.url))

            user = _load_session_user()
            if not user or not user.get('is_active', 1):
                session.clear()
                flash('用户不存在或已被停用', 'error')
                return redirect(url_for('auth.logout'))

            if user.get('role') not in allowed_roles:
                flash('权限不足', 'error')
                return redirect(url_for('blog.index'))

            return f(*args, **kwargs)
        return decorated_function
    return decorator


def admin_required(f):
    """要求管理员权限"""
    return role_required('admin')(f)


def can_edit_post(f):
    """
    检查用户是否可以编辑文章
    - admin和editor可以编辑所有文章
    - author只能编辑自己的文章
    """
    @wraps(f)
    def decorated_function(post_id, *args, **kwargs):
        if session.get('user_id') is None:
            flash('请先登录', 'warning')
            return redirect(url_for('auth.login', next=request.url))

        user = _load_session_user()
        if not user or not user.get('is_active', 1):
            session.clear()
            flash('用户不存在或已被停用', 'error')
            return redirect(url_for('auth.logout'))

        post = get_post_by_id(post_id)
        if not post:
            flash('文章不存在', 'error')
            return redirect(url_for('blog.index'))

        # admin和editor可以编辑所有文章
        if user.get('role') in ['admin', 'editor']:
            return f(post_id, *args, **kwargs)

        # author只能编辑自己的文章
        if user.get('role') == 'author':
            if post.get('author_id') == user.get('id'):
                return f(post_id, *args, **kwargs)
            else:
                flash('您只能编辑自己的文章', 'error')
                return redirect(url_for('blog.view_post', post_id=post_id))

        flash('权限不足', 'error')
        return redirect(url_for('blog.index'))

    return decorated_function


def can_delete_post(f):
    """
    检查用户是否可以删除文章
    - 只有admin可以删除文章
    """
    @wraps(f)
    def decorated_function(post_id, *args, **kwargs):
        if session.get('user_id') is None:
            flash('请先登录', 'warning')
            return redirect(url_for('auth.login', next=request.url))

        user = _load_session_user()
        if not user or not user.get('is_active', 1):
            session.clear()
            flash('用户不存在或已被停用', 'error')
            return redirect(url_for('auth.logout'))

        # 只有admin可以删除文章
        if user.get('role') != 'admin':
            flash('只有管理员可以删除文章', 'error')
            return redirect(url_for('admin.admin_dashboard'))

        return f(post_id, *args, **kwargs)

    return decorated_function


def can_manage_users(f):
    """检查用户是否可以管理其他用户（仅admin）"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if session.get('user_id') is None:
            flash('请先登录', 'warning')
            return redirect(url_for('auth.login', next=request.url))

        user = _load_session_user()
        if not user or not user.get('is_active', 1) or user.get('role') != 'admin':
            flash('只有管理员可以管理用户', 'error')
            return redirect(url_for('admin.admin_dashboard'))

        return f(*args, **kwargs)
    return decorated_function


def get_current_user():
    """获取当前登录用户信息"""
    return _load_session_user()
