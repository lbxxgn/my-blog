"""管理员备份页面路由的分支覆盖（服务层已打桩，不写真实文件）。"""

import io

import pytest
from werkzeug.exceptions import RequestEntityTooLarge

import backend.config as config
from backend.routes.admin import backup as backup_routes
from backend.services import backup as backup_service

pytestmark = pytest.mark.integration


@pytest.fixture
def env(tmp_path, monkeypatch, temp_db):
    uploads = tmp_path / 'uploads'
    uploads.mkdir()
    backups = tmp_path / 'backups'
    backups.mkdir()
    monkeypatch.setattr(config, 'UPLOAD_FOLDER', uploads)
    monkeypatch.setattr(config, 'BACKUP_DIR', backups)
    return {'uploads': uploads, 'backups': backups}


def _login(client, user):
    client.post('/login', data={
        'username': user['username'],
        'password': user['password'],
    })


def _fake_archive(env, name='blog_backup_x.zip'):
    path = env['backups'] / name
    path.write_bytes(b'PK\x03\x04fake')
    return path


def _restore_result(**overrides):
    data = {
        'manifest': {'format_version': 1},
        'database_size': 1024,
        'upload_files': 2,
        'safety_backup': 'pre_restore_x.zip',
        'migrations': {'applied': 0, 'skipped': 0, 'failed': []},
    }
    data.update(overrides)
    return data


class TestBackupPage:

    def test_stats_failure_falls_back_to_defaults(self, client, test_admin_user, env, monkeypatch):
        monkeypatch.setattr(backup_service, 'get_backup_stats',
                            lambda: (_ for _ in ()).throw(RuntimeError('db down')))
        _login(client, test_admin_user)

        response = client.get('/admin/backup')

        assert response.status_code == 200
        assert '备份与恢复' in response.get_data(as_text=True)


class TestCreateJob:

    def test_start_failure_shows_error_flash(self, client, test_admin_user, env, monkeypatch):
        monkeypatch.setattr(backup_service, 'start_backup_job',
                            lambda: (_ for _ in ()).throw(RuntimeError('disk full')))
        _login(client, test_admin_user)

        response = client.post('/admin/backup/create', follow_redirects=True)

        assert response.status_code == 200
        assert '备份失败：disk full' in response.get_data(as_text=True)

    def test_missing_job_returns_404(self, client, test_admin_user, env):
        _login(client, test_admin_user)

        response = client.get('/admin/backup/job/does-not-exist')

        assert response.status_code == 404
        assert response.get_json() == {'success': False, 'error': '任务不存在'}


class TestDownload:

    def test_invalid_name_returns_404(self, client, test_admin_user, env):
        _login(client, test_admin_user)

        assert client.get('/admin/backup/download/..%2Fetc%2Fpasswd').status_code == 404

    def test_known_backup_is_downloaded(self, client, test_admin_user, env):
        archive = _fake_archive(env)
        _login(client, test_admin_user)

        response = client.get(f'/admin/backup/download/{archive.name}')

        assert response.status_code == 200
        assert response.data[:2] == b'PK'


class TestDelete:

    def test_backup_error_is_flashed(self, client, test_admin_user, env):
        _login(client, test_admin_user)

        response = client.post('/admin/backup/delete', data={'name': 'missing.zip'},
                               follow_redirects=True)

        assert '删除失败' in response.get_data(as_text=True)

    def test_unexpected_error_is_logged(self, client, test_admin_user, env, monkeypatch):
        monkeypatch.setattr(backup_service, 'delete_backup',
                            lambda name: (_ for _ in ()).throw(RuntimeError('io error')))
        _login(client, test_admin_user)

        response = client.post('/admin/backup/delete', data={'name': 'x.zip'},
                               follow_redirects=True)

        assert '删除失败：io error' in response.get_data(as_text=True)


class TestRestoreValidation:

    def test_confirmation_is_required(self, client, test_admin_user, env):
        _login(client, test_admin_user)

        response = client.post('/admin/backup/restore', data={'confirm': 'yes'},
                               follow_redirects=True)

        assert '请输入 RESTORE' in response.get_data(as_text=True)

    def test_non_zip_upload_is_rejected(self, client, test_admin_user, env):
        _login(client, test_admin_user)

        response = client.post('/admin/backup/restore', data={
            'confirm': 'RESTORE',
            'backup_file': (io.BytesIO(b'data'), 'backup.tar'),
        }, content_type='multipart/form-data', follow_redirects=True)

        assert '只支持 ZIP 格式' in response.get_data(as_text=True)

    def test_missing_selection_is_rejected(self, client, test_admin_user, env):
        _login(client, test_admin_user)

        response = client.post('/admin/backup/restore', data={'confirm': 'RESTORE'},
                               follow_redirects=True)

        assert '请选择要恢复的备份文件' in response.get_data(as_text=True)


class TestRestoreOutcomes:

    def _post_named(self, client, archive):
        return client.post('/admin/backup/restore', data={
            'confirm': 'RESTORE', 'backup_name': archive.name,
        }, follow_redirects=True)

    def test_success_reports_safety_backup(self, client, test_admin_user, env, monkeypatch):
        archive = _fake_archive(env)
        monkeypatch.setattr(backup_service, 'inspect_archive',
                            lambda path: {'manifest': {'format_version': 1}})
        monkeypatch.setattr(backup_service, 'restore_backup_archive',
                            lambda path: _restore_result())
        _login(client, test_admin_user)

        body = self._post_named(client, archive).get_data(as_text=True)

        assert '恢复完成' in body
        assert 'pre_restore_x.zip' in body
        assert '请立即重启 Web 服务' in body

    def test_migration_failures_are_reported(self, client, test_admin_user, env, monkeypatch):
        archive = _fake_archive(env)
        monkeypatch.setattr(backup_service, 'inspect_archive',
                            lambda path: {'manifest': {}})
        monkeypatch.setattr(backup_service, 'restore_backup_archive', lambda path: _restore_result(
            safety_backup=None, migrations={'applied': 0, 'failed': ['009 broken']},
        ))
        _login(client, test_admin_user)

        body = self._post_named(client, archive).get_data(as_text=True)

        assert '009 broken' in body

    def test_applied_migrations_are_reported(self, client, test_admin_user, env, monkeypatch):
        archive = _fake_archive(env)
        monkeypatch.setattr(backup_service, 'inspect_archive', lambda path: {'manifest': {}})
        monkeypatch.setattr(backup_service, 'restore_backup_archive', lambda path: _restore_result(
            safety_backup=None, migrations={'applied': 3, 'failed': []},
        ))
        _login(client, test_admin_user)

        body = self._post_named(client, archive).get_data(as_text=True)

        assert '已自动应用 3 个数据库迁移' in body

    def test_restart_command_runs(self, client, test_admin_user, env, monkeypatch):
        archive = _fake_archive(env)
        calls = []
        monkeypatch.setattr(backup_service, 'inspect_archive', lambda path: {'manifest': {}})
        monkeypatch.setattr(backup_service, 'restore_backup_archive', lambda path: _restore_result())
        monkeypatch.setenv('BACKUP_RESTART_COMMAND', 'systemctl restart blog')
        monkeypatch.setattr(backup_routes.subprocess, 'Popen', lambda argv: calls.append(argv))
        _login(client, test_admin_user)

        body = self._post_named(client, archive).get_data(as_text=True)

        assert calls == [['systemctl', 'restart', 'blog']]
        assert '已触发服务重启' in body

    def test_restart_failure_is_reported(self, client, test_admin_user, env, monkeypatch):
        archive = _fake_archive(env)
        monkeypatch.setattr(backup_service, 'inspect_archive', lambda path: {'manifest': {}})
        monkeypatch.setattr(backup_service, 'restore_backup_archive', lambda path: _restore_result())
        monkeypatch.setenv('BACKUP_RESTART_COMMAND', 'systemctl restart blog')
        monkeypatch.setattr(backup_routes.subprocess, 'Popen',
                            lambda argv: (_ for _ in ()).throw(OSError('no systemctl')))
        _login(client, test_admin_user)

        body = self._post_named(client, archive).get_data(as_text=True)

        assert '自动重启失败' in body

    def test_too_large_request_is_reported(self, client, test_admin_user, env, monkeypatch):
        archive = _fake_archive(env)
        monkeypatch.setattr(backup_service, 'resolve_backup',
                            lambda name: (_ for _ in ()).throw(RequestEntityTooLarge()))
        _login(client, test_admin_user)

        body = self._post_named(client, archive).get_data(as_text=True)

        assert '备份文件过大' in body

    def test_backup_error_is_reported(self, client, test_admin_user, env):
        archive = _fake_archive(env)
        _login(client, test_admin_user)

        body = self._post_named(client, archive).get_data(as_text=True)

        assert '恢复失败' in body

    def test_unexpected_error_is_reported(self, client, test_admin_user, env, monkeypatch):
        archive = _fake_archive(env)
        monkeypatch.setattr(backup_service, 'resolve_backup',
                            lambda name: (_ for _ in ()).throw(RuntimeError('boom')))
        _login(client, test_admin_user)

        body = self._post_named(client, archive).get_data(as_text=True)

        assert '恢复失败：boom' in body

    def test_uploaded_archive_is_used_and_cleaned(self, client, test_admin_user, env, monkeypatch):
        monkeypatch.setattr(backup_service, 'inspect_archive', lambda path: {'manifest': {}})
        monkeypatch.setattr(backup_service, 'restore_backup_archive', lambda path: _restore_result())
        _login(client, test_admin_user)

        response = client.post('/admin/backup/restore', data={
            'confirm': 'RESTORE',
            'backup_file': (io.BytesIO(b'PK\x03\x04payload'), 'restore.ZIP'),
        }, content_type='multipart/form-data', follow_redirects=True)

        assert '恢复完成' in response.get_data(as_text=True)
        assert not list(env['backups'].glob('restore_upload_*.zip'))

    def test_max_content_length_is_restored(self, client, test_admin_user, env, monkeypatch):
        archive = _fake_archive(env)
        monkeypatch.setattr(backup_service, 'inspect_archive', lambda path: {'manifest': {}})
        monkeypatch.setattr(backup_service, 'restore_backup_archive', lambda path: _restore_result())
        _login(client, test_admin_user)
        original = client.application.config.get('MAX_CONTENT_LENGTH')

        self._post_named(client, archive)

        assert client.application.config.get('MAX_CONTENT_LENGTH') == original
