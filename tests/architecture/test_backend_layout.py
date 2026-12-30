"""第四阶段 backend 根目录白名单与兼容包装、路由契约守护测试。"""

import ast
from pathlib import Path

PROJECT_ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / 'pyproject.toml').is_file()
)

CORE_ROOT_MODULES = {'__init__.py', 'app.py', 'config.py', 'logger.py', 'auth_decorators.py'}
CLI_COMPAT_WRAPPERS = {
    'export.py', 'import_posts.py', 'import_blog.py', 'db_check.py', 'image_cleanup_tool.py',
}


def test_backend_root_only_has_core_and_thin_cli_wrappers():
    root_py = {p.name for p in (PROJECT_ROOT / 'backend').glob('*.py')}
    assert root_py == CORE_ROOT_MODULES | CLI_COMPAT_WRAPPERS, (
        f'backend 根目录出现未约定模块：{sorted(root_py - (CORE_ROOT_MODULES | CLI_COMPAT_WRAPPERS))}'
    )
    assert not (PROJECT_ROOT / 'backend' / 'image_processor.py').exists()
    assert (PROJECT_ROOT / 'backend' / 'utils' / 'image_processor.py').is_file()


def test_cli_wrappers_are_thin_forwarders_without_logic():
    for name in CLI_COMPAT_WRAPPERS:
        path = PROJECT_ROOT / 'backend' / name
        tree = ast.parse(path.read_text(encoding='utf-8'))
        defs = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        assert not defs, f'兼容包装 {name} 不应包含函数/类实现'
        assert len(path.read_text(encoding='utf-8').splitlines()) < 35

    mcp_entry = (PROJECT_ROOT / 'scripts' / 'mcp_server.py').read_text(encoding='utf-8')
    mcp_tree = ast.parse(mcp_entry)
    assert not [n for n in mcp_tree.body if isinstance(n, ast.FunctionDef)]
    assert (PROJECT_ROOT / 'backend' / 'integrations' / 'mcp.py').is_file()


def test_extension_legacy_and_mobile_route_contract_unchanged(client):
    rules = {(r.rule, r.endpoint) for r in client.application.url_map.iter_rules()}
    expected = {
        ('/knowledge_base/api/plugin/validate', 'knowledge_base.plugin_validate'),
        ('/knowledge_base/api/plugin/submit', 'knowledge_base.plugin_submit'),
        ('/knowledge_base/api/plugin/recent', 'knowledge_base.get_recent_captures'),
        ('/knowledge_base/quick-note', 'knowledge_base.quick_note'),
        ('/knowledge_base/timeline', 'knowledge_base.timeline'),
        ('/knowledge_base/incubator', 'knowledge_base.incubator'),
        ('/api/plugin/submit', 'legacy.plugin_submit'),
        ('/api/plugin/recent', 'legacy.plugin_recent'),
        ('/mobile/my-posts', 'blog.mobile_my_posts'),
        ('/mobile/upload', 'mobile.mobile_upload_image'),
    }
    assert expected <= rules, f'缺失兼容路由：{sorted(expected - rules)}'

    # 卡片与网页批注接口已随统一内容模型废弃下线
    assert not any('cards' in r or 'annotations' in r for r, _ in rules)

    # knowledge_base 包拆分后原模块公开常量与蓝图仍可导入
    from backend.routes.knowledge_base import MAX_PLUGIN_CONTENT_BYTES, knowledge_base_bp
    assert MAX_PLUGIN_CONTENT_BYTES == 1024 * 1024
    assert knowledge_base_bp.name == 'knowledge_base'


def test_plugin_and_legacy_http_endpoints_work_after_split(client, temp_db, test_user):
    from backend.models import generate_api_key

    api_key = generate_api_key(test_user['id'])
    r1 = client.post('/knowledge_base/api/plugin/validate', headers={'X-API-Key': api_key})
    assert r1.status_code == 200
    assert r1.get_json() == {'success': True, 'user_id': test_user['id']}

    # legacy_bp 通过 current_app.view_functions 转发到拆分后的插件子模块
    r2 = client.get('/api/plugin/recent', headers={'X-API-Key': api_key})
    assert r2.status_code == 200 and r2.get_json()['success'] is True
