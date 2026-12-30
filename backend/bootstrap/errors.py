"""错误处理器（404 / 500 / 数据库异常 / 413）。"""

import sqlite3

from flask import flash, jsonify, redirect, render_template, request, url_for

from backend.config import MAX_CONTENT_LENGTH

__all__ = ['register_error_handlers']


def register_error_handlers(app):
    from backend.logger import log_error

    @app.errorhandler(404)
    def not_found_error(error):
        context = (
            f'404 Not Found | {request.method} {request.full_path} '
            f'| IP: {request.remote_addr} '
            f'| Referer: {request.referrer or "-"} '
            f'| UA: {request.user_agent or "-"}'
        )
        app.logger.warning(context)
        return render_template('error.html', status_code=404), 404

    @app.errorhandler(500)
    def internal_error(error):
        log_error(error, context='500 Internal Server Error')

        if app.config.get('DEBUG'):
            error_message = str(error)
        else:
            error_message = "服务器内部错误，请稍后重试"

        return render_template('error.html', status_code=500, error=error_message), 500

    @app.errorhandler(sqlite3.Error)
    def database_error(error):
        log_error(error, context='Database Error')

        if app.config.get('DEBUG'):
            error_message = f"数据库错误: {str(error)}"
        else:
            error_message = "数据库错误，请稍后重试"

        return render_template('error.html', status_code=500, error=error_message), 500

    @app.errorhandler(429)
    def rate_limit_exceeded(error):
        # JSON/AJAX 调用统一返回 JSON 并带 Retry-After；浏览器直接访问仍使用错误页，
        # 登录表单被限流时跳回登录页展示中文 flash，避免用户面对生硬的错误页。
        limit_obj = getattr(error, 'limit', None)
        retry_after = 60
        if limit_obj is not None and hasattr(limit_obj, 'get_expiry'):
            try:
                retry_after = max(1, int(limit_obj.get_expiry()))
            except Exception:
                retry_after = 60
        elif '5 minute' in str(getattr(error, 'description', '')):
            retry_after = 300

        app.logger.warning(
            f'429 Too Many Requests | {request.method} {request.full_path} '
            f'| IP: {request.remote_addr} | {getattr(error, "description", "")}'
        )
        wants_json = (
            request.is_json
            or request.path.startswith('/api/')
            or request.path.startswith('/admin/ai/')
            or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            or request.accept_mimetypes.best == 'application/json'
        )
        retry_label = f'{max(1, retry_after // 60)} 分钟' if retry_after >= 60 else f'{retry_after} 秒'
        headers = {'Retry-After': str(retry_after)}
        if wants_json:
            return jsonify({
                'success': False,
                'error': f'操作太频繁，请约 {retry_label}后再试',
                'retry_after': retry_after,
            }), 429, headers

        if request.path == '/login' and request.method == 'POST':
            mins = max(1, round(retry_after / 60))
            flash(f'登录尝试过于频繁，请约 {mins} 分钟后再试', 'error')
            resp = redirect(url_for('auth.login'))
            resp.status_code = 303
            resp.headers['Retry-After'] = str(retry_after)
            return resp

        return render_template('error.html', status_code=429,
                               error='操作太频繁，请稍后再试'), 429, headers

    @app.errorhandler(413)
    def request_entity_too_large(error):
        log_error(error, context='413 Payload Too Large')
        limit_mb = MAX_CONTENT_LENGTH // 1024 // 1024

        if request.path.startswith('/admin/upload') or request.path.startswith('/api/'):
            return jsonify({
                'success': False,
                'error': f'文件太大，最大允许上传 {limit_mb}MB'
            }), 413

        return render_template('error.html', status_code=413, error=f'上传的文件太大，最大允许 {limit_mb}MB'), 413
