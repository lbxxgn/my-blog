"""旧客户端路径兼容入口。

浏览器插件仍在使用顶层 /api/plugin/*（无 /knowledge_base 前缀），
保留为独立 blueprint 转发到 knowledge_base 对应视图。
已废弃的卡片与批注路径不再提供转发（请求将返回 404）。
"""
from flask import Blueprint, current_app, redirect, url_for

legacy_bp = Blueprint('legacy', __name__)


@legacy_bp.route('/new', methods=['GET', 'POST'])
def legacy_new_post():
    """历史新建文章入口，302 重定向到后台新建页。"""
    return redirect(url_for('admin.new_post'), code=302)


@legacy_bp.route('/api/plugin/validate', methods=['POST'])
def plugin_validate():
    return current_app.view_functions['knowledge_base.plugin_validate']()


@legacy_bp.route('/api/plugin/submit', methods=['POST'])
def plugin_submit():
    return current_app.view_functions['knowledge_base.plugin_submit']()


@legacy_bp.route('/api/plugin/recent', methods=['GET'])
def plugin_recent():
    return current_app.view_functions['knowledge_base.get_recent_captures']()
