"""第四阶段工具模块迁移、命令行入口与包装兼容测试。"""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / 'pyproject.toml').is_file()
)


def _clean_subprocess_env(db_path, tmp_path, export_dir):
    env = os.environ.copy()
    env.pop('PYTHONPATH', None)
    env.update({
        'DATABASE_URL': f'sqlite:///{db_path}',
        'EXPORT_DIR': str(export_dir),
        'LOG_DIR': str(tmp_path / 'logs'),
        'TESTING': '1',
        'BACKGROUND_WORKERS_DISABLED': '1',
        'SKIP_SECRET_KEY_CHECK': '1',
        'PYTHONDONTWRITEBYTECODE': '1',
    })
    return env


def test_module_export_and_legacy_wrapper_export(temp_db, test_admin_user, tmp_path):
    from backend.models import create_post

    create_post('导出走查文章', '<p>正文内容</p>', True, None, test_admin_user['id'])

    mod_export_dir = tmp_path / 'mod_exports'
    env1 = _clean_subprocess_env(temp_db, tmp_path, mod_export_dir)
    p1 = subprocess.run(
        [sys.executable, '-m', 'backend.services.transfer.export'],
        cwd=PROJECT_ROOT, env=env1, text=True, capture_output=True, timeout=60,
    )
    assert p1.returncode == 0, f'stdout:\n{p1.stdout}\nstderr:\n{p1.stderr}'
    assert 'Exported' in p1.stdout
    assert list(mod_export_dir.rglob('*.json'))

    wrap_export_dir = tmp_path / 'wrap_exports'
    env2 = _clean_subprocess_env(temp_db, tmp_path, wrap_export_dir)
    p2 = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / 'backend' / 'export.py')],
        cwd=tmp_path, env=env2, text=True, capture_output=True, timeout=60,
    )
    assert p2.returncode == 0, f'stdout:\n{p2.stdout}\nstderr:\n{p2.stderr}'
    assert list(wrap_export_dir.rglob('*.json'))


def test_db_check_cleanup_and_import_wrappers_from_external_cwd(temp_db, tmp_path):
    db_check = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / 'backend' / 'db_check.py'), 'check'],
        cwd=tmp_path, env=_clean_subprocess_env(temp_db, tmp_path, tmp_path / 'ex1'),
        text=True, capture_output=True, timeout=60,
    )
    assert db_check.returncode == 0, db_check.stdout + db_check.stderr
    assert '数据库' in db_check.stdout

    cleanup = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / 'backend' / 'image_cleanup_tool.py'), '--help'],
        cwd=tmp_path, env=_clean_subprocess_env(temp_db, tmp_path, tmp_path / 'ex2'),
        text=True, capture_output=True, timeout=60,
    )
    assert cleanup.returncode == 0, cleanup.stderr
    assert 'usage:' in cleanup.stdout and '--dry-run' in cleanup.stdout

    bad_import = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / 'backend' / 'import_posts.py')],
        cwd=tmp_path, env=_clean_subprocess_env(temp_db, tmp_path, tmp_path / 'ex3'),
        text=True, capture_output=True, timeout=60,
    )
    assert bad_import.returncode == 1
    assert 'Usage:' in bad_import.stdout


def test_netease_cli_main_arguments_and_missing_file(tmp_path, monkeypatch):
    from backend.services.transfer import netease

    calls = []
    monkeypatch.setattr(netease, 'import_blogs_from_xml', lambda path, author_id=2: calls.append((path, author_id)))
    xml_file = tmp_path / 'blogs.xml'
    xml_file.write_text('<xml />', encoding='utf-8')

    assert netease.main([str(xml_file), '--author-id', '5']) == 0
    assert calls == [(str(xml_file.resolve()), 5)]

    assert netease.main([str(tmp_path / 'not_exist.xml')]) == 1


def test_mcp_entry_script_help_from_outside_root_without_pythonpath(tmp_path, temp_db):
    env = _clean_subprocess_env(temp_db, tmp_path, tmp_path / 'ex_mcp')
    proc = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / 'scripts' / 'mcp_server.py'), '--help'],
        cwd=tmp_path, env=env, text=True, capture_output=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert '--read-only' in proc.stdout and '--user-id' in proc.stdout


def test_mcp_implementation_and_wrapper_share_same_functions(temp_db, test_user):
    from backend.integrations import mcp as mcp_impl

    catalog = mcp_impl._build_tool_catalog(('read',), None)
    assert isinstance(catalog, list)
    init = mcp_impl.handle_message(
        {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}},
        test_user['id'], ('read',), None, catalog,
    )
    assert init['result']['serverInfo']['name'] == 'my-blog-personal-agent'

    spec = importlib.util.spec_from_file_location('mcp_wrapper_test', PROJECT_ROOT / 'scripts' / 'mcp_server.py')
    wrapper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wrapper)
    assert wrapper.handle_message is mcp_impl.handle_message
    assert wrapper._build_tool_catalog is mcp_impl._build_tool_catalog
    assert wrapper.main is mcp_impl.main


def test_relocated_library_modules_and_wrapper_identity():
    import backend.db_check as old_db
    import backend.export as old_export
    import backend.image_cleanup_tool as old_cleanup
    from backend.services import db_maintenance, media_cleanup
    from backend.services.transfer import export as transfer_export
    from backend.utils import image_processor

    assert old_db.check_database is db_maintenance.check_database
    assert old_export.export_to_json is transfer_export.export_to_json
    assert old_cleanup.clean_local_images is media_cleanup.clean_local_images
    assert callable(image_processor.generate_image_sizes)
    assert importlib.util.find_spec('backend.image_processor') is None
