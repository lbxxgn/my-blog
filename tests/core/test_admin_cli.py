"""首次部署引导：管理员账号创建与 flask CLI 命令。"""


import pytest
from werkzeug.security import check_password_hash

from backend.bootstrap import admin_user
from backend.models import get_user_by_username

STRONG_PASSWORD = 'Str0ngAdminPassw0rd'


def _set_env(monkeypatch, username='root', password=STRONG_PASSWORD):
    monkeypatch.setenv('ADMIN_USERNAME', username)
    monkeypatch.setenv('ADMIN_PASSWORD', password)


class TestAdminPasswordPolicy:

    def test_missing_env_raises_security_error(self, monkeypatch):
        monkeypatch.delenv('ADMIN_USERNAME', raising=False)
        monkeypatch.delenv('ADMIN_PASSWORD', raising=False)

        with pytest.raises(ValueError, match='SECURITY ERROR'):
            admin_user.create_admin_user()

    @pytest.mark.parametrize('password', [
        'Short1',                # 太短
        'alllowercase12345',     # 缺大写
        'ALLUPPERCASE12345',     # 缺小写
        'NoDigitsPassword',      # 缺数字
        'password',              # 弱口令
        'yoursecretpassword123!',  # 历史示例弱口令
    ])
    def test_weak_passwords_are_rejected(self, monkeypatch, password):
        _set_env(monkeypatch, password=password)

        with pytest.raises(ValueError):
            admin_user.create_admin_user()


class TestCreateAdminUser:

    def test_creates_admin_with_hashed_password(self, temp_db, monkeypatch, capsys):
        _set_env(monkeypatch)

        admin_user.create_admin_user()

        user = get_user_by_username('root')
        assert user is not None
        assert user['role'] == 'admin'
        assert check_password_hash(user['password_hash'], STRONG_PASSWORD)
        assert 'Created admin user' in capsys.readouterr().out

    def test_does_not_touch_existing_user(self, temp_db, monkeypatch, capsys):
        _set_env(monkeypatch)
        admin_user.create_admin_user()
        original = get_user_by_username('root')

        _set_env(monkeypatch, password='DifferentPassw0rdX')
        admin_user.create_admin_user()

        current = get_user_by_username('root')
        assert current['id'] == original['id']
        assert current['password_hash'] == original['password_hash']
        assert 'already exists' in capsys.readouterr().out

    def test_failed_insert_is_reported(self, temp_db, monkeypatch, capsys):
        _set_env(monkeypatch)
        monkeypatch.setattr(admin_user, 'create_user', lambda *args, **kwargs: None)

        admin_user.create_admin_user()

        assert 'Failed to create admin user' in capsys.readouterr().out


class TestInitCommand:

    def _invoke(self, client, monkeypatch, *args):
        _set_env(monkeypatch)
        runner = client.application.test_cli_runner()
        return runner.invoke(args=list(args))

    def test_init_command_creates_database_and_admin(
        self, client, temp_db, monkeypatch
    ):
        result = self._invoke(client, monkeypatch, 'init')

        assert result.exit_code == 0
        assert 'Database initialized successfully' in result.output
        assert get_user_by_username('root') is not None

    def test_init_command_is_idempotent(self, client, temp_db, monkeypatch):
        self._invoke(client, monkeypatch, 'init')

        result = self._invoke(client, monkeypatch, 'init')

        assert result.exit_code == 0
        assert 'already exists' in result.output


class TestEnsureAdminUserInitialized:
    """生产启动（gunicorn 导入 backend.app）时自动初始化空库管理员，但不干扰测试。"""

    def _runtime_app(self, monkeypatch):
        from types import SimpleNamespace
        monkeypatch.setattr(admin_user, '_is_test_runtime', lambda app: False)
        return SimpleNamespace(config={})

    def test_skips_in_test_runtime(self):
        from types import SimpleNamespace
        assert admin_user.ensure_admin_user_initialized(SimpleNamespace(config={'TESTING': True})) is False

    def test_creates_admin_on_empty_db_with_strong_env_password(self, temp_db, monkeypatch):
        app = self._runtime_app(monkeypatch)
        _set_env(monkeypatch, username='gadmin', password=STRONG_PASSWORD)

        created = admin_user.ensure_admin_user_initialized(app)

        assert created is True
        user = get_user_by_username('gadmin')
        assert user is not None and user['role'] == 'admin'
        assert check_password_hash(user['password_hash'], STRONG_PASSWORD)

    def test_defaults_username_to_admin_when_only_password_set(self, temp_db, monkeypatch):
        app = self._runtime_app(monkeypatch)
        monkeypatch.delenv('ADMIN_USERNAME', raising=False)
        monkeypatch.setenv('ADMIN_PASSWORD', STRONG_PASSWORD)

        assert admin_user.ensure_admin_user_initialized(app) is True
        assert get_user_by_username('admin') is not None

    def test_never_creates_or_resets_password_when_users_exist(self, temp_db, monkeypatch):
        from backend.models import create_user
        existing_id = create_user('existing', 'existing-hash', role='editor')
        app = self._runtime_app(monkeypatch)
        _set_env(monkeypatch, username='newadmin', password=STRONG_PASSWORD)

        assert admin_user.ensure_admin_user_initialized(app) is False
        assert get_user_by_username('newadmin') is None
        assert get_user_by_username('existing') is not None
        assert existing_id

    def test_empty_db_without_password_warns_but_does_not_raise(self, temp_db, monkeypatch, capsys):
        app = self._runtime_app(monkeypatch)
        monkeypatch.delenv('ADMIN_PASSWORD', raising=False)

        assert admin_user.ensure_admin_user_initialized(app) is False
        assert 'ADMIN_PASSWORD' in capsys.readouterr().err

    def test_empty_db_with_weak_password_fails_fast(self, temp_db, monkeypatch):
        app = self._runtime_app(monkeypatch)
        _set_env(monkeypatch, username='badadmin', password='weakpass')

        with pytest.raises(RuntimeError, match='自动创建管理员失败'):
            admin_user.ensure_admin_user_initialized(app)
        assert get_user_by_username('badadmin') is None

    def test_wsgi_import_creates_admin_in_fresh_db_and_preserves_on_restart(self, tmp_path):
        """模拟 gunicorn 直接加载 backend.app:app（无 __main__、无 TESTING），验证空库自动建号与重启幂等。"""
        import os
        import sqlite3
        import subprocess

        db_file = tmp_path / 'wsgi_fresh.db'
        logs_dir = tmp_path / 'logs'
        code = (
            "import os\n"
            "from backend.app import app\n"
            "from backend.models import get_user_by_username\n"
            "u = get_user_by_username('admin')\n"
            "assert u is not None, 'admin missing after WSGI import'\n"
            "print('WSGI_ADMIN_ID=' + str(u['id']))\n"
        )
        env = os.environ.copy()
        for k in ('TESTING', 'PYTEST_CURRENT_TEST'):
            env.pop(k, None)
        env.update({
            'DATABASE_URL': f'sqlite:///{db_file}',
            'LOG_DIR': str(logs_dir),
            'EXPORT_DIR': str(tmp_path / 'exports'),
            'BACKUP_DIR': str(tmp_path / 'backups'),
            'BACKUP_SCHEDULE_ENABLED': 'False',
            'BACKGROUND_WORKERS_DISABLED': '1',
            'SKIP_SECRET_KEY_CHECK': '1',
            'SECRET_KEY': 'wsgi-test-secret-key-0123456789abcdef',
            'ADMIN_USERNAME': 'admin',
            'ADMIN_PASSWORD': STRONG_PASSWORD,
            'PYTHONPATH': str(admin_user.__file__ and os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(admin_user.__file__))))),
        })
        proc1 = subprocess.run(
            [os.sys.executable, '-c', code], env=env, cwd=env['PYTHONPATH'],
            capture_output=True, text=True, timeout=90,
        )
        assert proc1.returncode == 0, proc1.stdout + proc1.stderr
        assert 'WSGI_ADMIN_ID=' in proc1.stdout

        # 重启时更换环境变量中的密码，不得覆盖已有管理员密码
        env['ADMIN_PASSWORD'] = 'AnotherStrongPass9'
        proc2 = subprocess.run(
            [os.sys.executable, '-c', code], env=env, cwd=env['PYTHONPATH'],
            capture_output=True, text=True, timeout=90,
        )
        assert proc2.returncode == 0, proc2.stdout + proc2.stderr
        first_id = proc1.stdout.split('WSGI_ADMIN_ID=')[1].strip().splitlines()[0]
        second_id = proc2.stdout.split('WSGI_ADMIN_ID=')[1].strip().splitlines()[0]
        assert first_id == second_id

        conn = sqlite3.connect(str(db_file))
        try:
            from werkzeug.security import check_password_hash as _check
            pw_hash = conn.execute('SELECT password_hash FROM users WHERE username=?', ('admin',)).fetchone()[0]
        finally:
            conn.close()
        assert _check(pw_hash, STRONG_PASSWORD) is True


class TestWeeklyReviewCommand:

    def _invoke(self, client, monkeypatch, *args):
        runner = client.application.test_cli_runner()
        return runner.invoke(args=list(args))

    def test_reports_when_no_candidates(self, client, temp_db, monkeypatch):
        result = self._invoke(client, monkeypatch, 'weekly-review')

        assert result.exit_code == 0
        assert '没有可生成回顾的用户' in result.output

    def test_generates_for_ai_enabled_user(
        self, client, test_admin_user, temp_db, monkeypatch
    ):
        from backend.models import update_user_ai_config

        update_user_ai_config(test_admin_user['id'], {
            'ai_tag_generation_enabled': True,
            'ai_provider': 'dashscope',
            'ai_model': 'qwen-turbo',
            'ai_api_key': 'sk-test',
        })
        from backend.services import weekly_review
        monkeypatch.setattr(weekly_review, 'generate_weekly_review', lambda user_id: {
            'success': True, 'title': 'Week 1', 'url': '/post/1', 'ai_used': True,
        })

        result = self._invoke(client, monkeypatch, 'weekly-review')

        assert result.exit_code == 0
        assert 'AI版' in result.output or 'AI' in result.output
        assert 'Week 1' in result.output

    def test_existing_review_is_reported(
        self, client, test_admin_user, temp_db, monkeypatch
    ):
        from backend.models import update_user_ai_config

        update_user_ai_config(test_admin_user['id'], {'ai_tag_generation_enabled': True,
                                                      'ai_api_key': 'sk-test'})
        from backend.services import weekly_review
        monkeypatch.setattr(weekly_review, 'generate_weekly_review', lambda user_id: {
            'exists': True, 'title': 'Already There', 'url': '/post/9',
        })

        result = self._invoke(client, monkeypatch, 'weekly-review')

        assert '本周回顾已存在' in result.output

    def test_failure_and_exception_are_reported(
        self, client, test_admin_user, temp_db, monkeypatch
    ):
        from backend.models import update_user_ai_config

        update_user_ai_config(test_admin_user['id'], {'ai_tag_generation_enabled': True,
                                                      'ai_api_key': 'sk-test'})
        from backend.services import weekly_review

        monkeypatch.setattr(weekly_review, 'generate_weekly_review',
                            lambda user_id: {'success': False, 'error': 'no stats'})
        result = self._invoke(client, monkeypatch, 'weekly-review')
        assert '生成失败: no stats' in result.output

        def _boom(user_id):
            raise RuntimeError('db gone')

        monkeypatch.setattr(weekly_review, 'generate_weekly_review', _boom)
        result = self._invoke(client, monkeypatch, 'weekly-review')
        assert '生成异常: db gone' in result.output

    def test_falls_back_to_first_admin_without_ai_users(
        self, client, test_admin_user, temp_db, monkeypatch
    ):
        calls = []
        from backend.services import weekly_review
        monkeypatch.setattr(weekly_review, 'generate_weekly_review',
                            lambda user_id: calls.append(user_id) or {'success': True,
                                                                      'title': 'Fallback',
                                                                      'url': '/post/1'})

        result = self._invoke(client, monkeypatch, 'weekly-review')

        assert result.exit_code == 0
        assert calls == [test_admin_user['id']]
        assert 'Fallback' in result.output
