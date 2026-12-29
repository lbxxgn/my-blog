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
