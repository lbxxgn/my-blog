"""P0 工具链与扩展脚本回归测试：CLI、路径解析、兼容包装与 CI 卡口。"""

import hashlib
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / 'pyproject.toml').is_file()
)
API_KEY_SCRIPT = PROJECT_ROOT / 'extensions' / 'browser' / 'generate-api-key.py'
SETUP_TEST_SCRIPT = PROJECT_ROOT / 'extensions' / 'browser' / 'setup-test.sh'
SYNC_SCRIPT = PROJECT_ROOT / 'scripts' / 'sync-extensions.sh'

KEY_PATTERN = re.compile(r'(?m)^[A-Za-z0-9_-]{40,}$')


def _extract_key(output):
    matches = KEY_PATTERN.findall(output)
    assert matches, f'未在输出中找到 API Key：\n{output}'
    return matches[-1]


def _assert_key_stored_hashed(db_path, user_id, api_key):
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            'SELECT api_key, is_active FROM api_keys WHERE user_id = ?', (user_id,)
        ).fetchall()
    finally:
        conn.close()
    expected_hash = hashlib.sha256(api_key.encode('utf-8')).hexdigest()
    assert (expected_hash, 1) in rows
    assert all(row[0] != api_key for row in rows)


def _subprocess_env(db_path, tmp_path):
    env = os.environ.copy()
    env.update({
        'DATABASE_URL': f'sqlite:///{db_path}',
        'TESTING': '1',
        'BACKGROUND_WORKERS_DISABLED': '1',
        'SKIP_SECRET_KEY_CHECK': '1',
        'PYTHONDONTWRITEBYTECODE': '1',
        'LOG_DIR': str(tmp_path / 'logs'),
        'EXPORT_DIR': str(tmp_path / 'exports'),
    })
    return env


class TestApiKeyServiceAndCli:

    def test_flask_cli_generates_verifiable_hashed_key(self, client, temp_db, test_admin_user):
        runner = client.application.test_cli_runner()
        result = runner.invoke(args=['generate-api-key', '--username', test_admin_user['username']])

        assert result.exit_code == 0, result.output
        api_key = _extract_key(result.output)
        assert test_admin_user['username'] in result.output
        _assert_key_stored_hashed(temp_db, test_admin_user['id'], api_key)

    def test_flask_cli_rejects_unknown_and_empty_username(self, client, temp_db, test_admin_user):
        runner = client.application.test_cli_runner()

        unknown = runner.invoke(args=['generate-api-key', '--username', 'no_such_user_xyz'])
        assert unknown.exit_code != 0
        assert '不存在' in unknown.output

        empty = runner.invoke(args=['generate-api-key', '--username', '   '])
        assert empty.exit_code != 0
        assert '不能为空' in empty.output

    def test_service_rejects_inactive_user(self, temp_db, test_user):
        from backend.models.db import get_db_context
        from backend.services.api_keys import ApiKeyUserError, issue_api_key_for_username

        with get_db_context() as conn:
            conn.execute('UPDATE users SET is_active = 0 WHERE id = ?', (test_user['id'],))
            conn.commit()

        with pytest.raises(ApiKeyUserError, match='已停用'):
            issue_api_key_for_username(test_user['username'])

    @pytest.mark.parametrize('mode', ['option', 'positional', 'interactive'])
    def test_legacy_script_works_from_unrelated_cwd_and_respects_database_url(
        self, temp_db, test_admin_user, tmp_path, mode
    ):
        outside_cwd = tmp_path / 'outside directory with spaces'
        outside_cwd.mkdir()
        env = _subprocess_env(temp_db, tmp_path)

        if mode == 'option':
            cmd = [sys.executable, str(API_KEY_SCRIPT), '--username', test_admin_user['username']]
            input_text = None
        elif mode == 'positional':
            cmd = [sys.executable, str(API_KEY_SCRIPT), test_admin_user['username']]
            input_text = None
        else:
            cmd = [sys.executable, str(API_KEY_SCRIPT)]
            input_text = test_admin_user['username'] + '\n'

        proc = subprocess.run(
            cmd, cwd=outside_cwd, env=env, input=input_text,
            text=True, capture_output=True, timeout=60,
        )

        assert proc.returncode == 0, f'stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}'
        api_key = _extract_key(proc.stdout)
        assert str(Path(temp_db).resolve()) in proc.stdout
        _assert_key_stored_hashed(temp_db, test_admin_user['id'], api_key)
        assert not (PROJECT_ROOT / 'extensions' / 'db').exists()
        assert not (outside_cwd / 'db').exists()

    def test_legacy_script_unknown_user_fails_cleanly(self, temp_db, tmp_path):
        proc = subprocess.run(
            [sys.executable, str(API_KEY_SCRIPT), '--username', 'missing_user_404'],
            cwd=tmp_path, env=_subprocess_env(temp_db, tmp_path),
            text=True, capture_output=True, timeout=60,
        )
        assert proc.returncode == 1
        assert '不存在' in proc.stderr
        assert KEY_PATTERN.findall(proc.stdout) == []


class TestExtensionScriptsAndGates:

    def test_setup_test_script_works_from_any_directory(self, tmp_path):
        proc = subprocess.run(
            ['bash', str(SETUP_TEST_SCRIPT)],
            cwd=tmp_path, text=True, capture_output=True, timeout=30,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert 'cd ../backend' not in proc.stdout
        assert str(PROJECT_ROOT) in proc.stdout
        assert '❌' not in proc.stdout

    def test_visual_fixture_moved_out_of_extension_runtime_dir(self):
        assert not (PROJECT_ROOT / 'extensions' / 'browser' / 'debug-test.html').exists()
        page = (PROJECT_ROOT / 'tests' / 'visual' / 'extension-test.html').read_text(encoding='utf-8')
        assert 'Extension Test Page' in page

    def test_sync_extensions_check_is_readonly_and_detects_drift(self, tmp_path):
        shared_files = [
            'background/api-client.js', 'background/auth-manager.js', 'background/service-worker.js',
            'content/content-bundle.js', 'content/content.css', 'content/content.js',
            'content/selector.js', 'content/toolbar.js',
            'popup/popup.css', 'popup/popup.html', 'popup/popup.js',
        ]
        for platform in ('browser', 'safari'):
            for rel in shared_files:
                src = PROJECT_ROOT / 'extensions' / platform / rel
                dst = tmp_path / 'extensions' / platform / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        script_copy = tmp_path / 'scripts' / 'sync-extensions.sh'
        script_copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SYNC_SCRIPT, script_copy)

        ok = subprocess.run(['bash', str(script_copy), '--check'], capture_output=True, text=True)
        assert ok.returncode == 0, ok.stderr

        target = tmp_path / 'extensions' / 'safari' / 'content' / 'toolbar.js'
        target.write_text('// deliberate drift\n', encoding='utf-8')
        check = subprocess.run(['bash', str(script_copy), '--check'], capture_output=True, text=True)
        assert check.returncode == 1
        assert 'content/toolbar.js' in check.stderr
        # --check 绝不能覆盖漂移文件
        assert target.read_text(encoding='utf-8') == '// deliberate drift\n'

        sync = subprocess.run(['bash', str(script_copy)], capture_output=True, text=True)
        assert sync.returncode == 0, sync.stderr
        assert target.read_bytes() == (tmp_path / 'extensions' / 'browser' / 'content' / 'toolbar.js').read_bytes()

        usage = subprocess.run(['bash', str(script_copy), '--bogus'], capture_output=True, text=True)
        assert usage.returncode == 2

    def test_real_extensions_are_in_sync_and_package_metadata_clean(self):
        proc = subprocess.run(['bash', str(SYNC_SCRIPT), '--check'], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        import json
        pkg = json.loads((PROJECT_ROOT / 'frontend' / 'package.json').read_text(encoding='utf-8'))
        assert pkg['name'] == 'my-blog-kb-editor'
        assert pkg['private'] is True
        assert pkg['license'] == 'MIT'
        assert 'main' not in pkg
        assert (PROJECT_ROOT / 'LICENSE').is_file()

    def test_new_make_gates_pass(self):
        proc = subprocess.run(
            ['make', '-C', str(PROJECT_ROOT), 'lint', 'js-check', 'extension-check'],
            capture_output=True, text=True, timeout=120,
        )
        assert proc.returncode == 0, f'stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}'

    def test_markdown_relative_links_resolve(self):
        broken = []
        link_re = re.compile(r'(?<!!)\[[^\]]*\]\(([^)\s]+)(?:\s+[^)]*)?\)')
        for md in PROJECT_ROOT.rglob('*.md'):
            # 排除依赖、虚拟环境与构建缓存目录（仓库根 .venv 内第三方包文档不在项目检查范围）
            if {'.git', '.venv', 'venv', 'node_modules', '.npm-cache'} & set(md.parts):
                continue
            text = md.read_text(encoding='utf-8', errors='ignore')
            # 去掉围栏代码块与行内代码，避免把示例代码误判为链接
            text = re.sub(r'```.*?```', '', text, flags=re.S)
            text = re.sub(r'`[^`\n]*`', '', text)
            for match in link_re.finditer(text):
                target = match.group(1).strip('<>')
                if target.startswith(('http://', 'https://', 'mailto:', '#')):
                    continue
                rel = target.split('#', 1)[0]
                if not rel or any(ch in rel for ch in '*${}'):
                    continue
                dest = (PROJECT_ROOT / rel.lstrip('/')) if rel.startswith('/') else (md.parent / rel)
                if not dest.resolve().exists():
                    line_no = md.read_text(encoding='utf-8', errors='ignore')[:match.start()].count('\n') + 1
                    broken.append(f'{md.relative_to(PROJECT_ROOT)}:{line_no} -> {target}')
        assert not broken, '存在失效的 Markdown 相对链接：\n' + '\n'.join(broken[:40])
