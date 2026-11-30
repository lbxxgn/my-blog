"""备份服务边界分支：统计、任务、调度、结构校验与恢复回滚。"""

import errno
import json
import sqlite3
import stat
import sys
import zipfile
from pathlib import Path

import pytest

import backend.config as config
from backend.services import backup as svc


@pytest.fixture
def env(tmp_path, monkeypatch, temp_db):
    uploads = tmp_path / 'uploads'
    (uploads / 'images').mkdir(parents=True)
    (uploads / 'images' / 'sample.jpg').write_bytes(b'jpeg')
    backups = tmp_path / 'backups'
    backups.mkdir()
    monkeypatch.setattr(config, 'UPLOAD_FOLDER', uploads)
    monkeypatch.setattr(config, 'BACKUP_DIR', backups)
    monkeypatch.setattr(svc, '_apply_migrations',
                        lambda: {'applied': 0, 'skipped': 0, 'failed': []})
    return {'db': Path(config.get_db_path()), 'uploads': uploads, 'backups': backups}


def _manifest(**overrides):
    data = {'format': svc.BACKUP_FORMAT, 'format_version': 1}
    data.update(overrides)
    return json.dumps(data)


def _make_zip(path, entries):
    with zipfile.ZipFile(path, 'w') as zf:
        for name, payload in entries:
            if isinstance(payload, zipfile.ZipInfo):
                zf.writestr(payload, b'')
            else:
                zf.writestr(name, payload)
    return path


class TestStats:

    def test_dir_stats_missing_path(self, tmp_path):
        assert svc._dir_stats(tmp_path / 'nope') == (0, 0)

    def test_backup_stats_disk_error_is_zero(self, env, monkeypatch):
        monkeypatch.setattr(svc.shutil, 'disk_usage',
                            lambda path: (_ for _ in ()).throw(OSError('no disk')))

        stats = svc.get_backup_stats()

        assert stats['disk_free'] == 0
        assert stats['disk_total'] == 0
        assert stats['upload_files'] == 1

    def test_backup_stats_counts_known_backups(self, env):
        (env['backups'] / 'blog_backup_a.zip').write_bytes(b'12345')
        (env['backups'] / 'scheduled_backup_b.zip').write_bytes(b'12')
        (env['backups'] / 'ignored.zip').write_bytes(b'1')

        stats = svc.get_backup_stats()

        assert stats['backup_count'] == 2
        assert stats['backup_bytes'] == 7

    def test_unique_archive_path_avoids_collision(self, tmp_path):
        (tmp_path / 'blog_backup_20260101_000000.zip').write_bytes(b'x')

        path = svc._unique_archive_path(tmp_path, 'blog_backup_', '20260101_000000')

        assert path.name == 'blog_backup_20260101_000000_1.zip'

    def test_database_summary_counts_and_migrations(self, tmp_path):
        db = tmp_path / 'summary.db'
        conn = sqlite3.connect(db)
        conn.execute('CREATE TABLE posts (id INTEGER)')
        conn.execute('CREATE TABLE schema_migrations (version TEXT)')
        conn.execute("INSERT INTO posts VALUES (1)")
        conn.execute("INSERT INTO schema_migrations VALUES ('001')")
        conn.commit()
        conn.close()

        summary = svc._database_summary(db)

        assert summary['counts'] == {'posts': 1}
        assert summary['migrations'] == ['001']
        assert 'users' not in summary['counts']


class TestCreateArchive:

    def test_missing_database_raises(self, env, monkeypatch):
        monkeypatch.setattr(config, 'get_db_path',
                            lambda: str(env['backups'] / 'missing.db'))

        with pytest.raises(svc.BackupError, match='数据库文件不存在'):
            svc.create_backup_archive()

    def test_failure_removes_partial_archive(self, env, monkeypatch):
        def _boom(destination):
            raise svc.BackupError('snapshot failed')

        monkeypatch.setattr(svc, '_snapshot_database', _boom)

        with pytest.raises(svc.BackupError, match='snapshot failed'):
            svc.create_backup_archive()

        assert not list(env['backups'].glob('*.zip'))
        assert not list(env['backups'].glob('.backup_*'))

    def test_uploads_zip_skips_missing_dir(self, tmp_path):
        target = tmp_path / 'a.zip'
        with zipfile.ZipFile(target, 'w') as zf:
            assert svc._add_uploads_to_zip(zf, tmp_path / 'nope') == (0, 0)

    def test_uploads_zip_skips_vanished_file(self, env):
        class _VanishingZip:
            def write(self, *args, **kwargs):
                raise FileNotFoundError('gone')

        assert svc._add_uploads_to_zip(_VanishingZip(), env['uploads']) == (0, 0)


class TestJobs:

    def _run_synchronously(self, monkeypatch):
        class _ImmediateThread:
            def __init__(self, target=None, **kwargs):
                self.target = target

            def start(self):
                self.target()

        monkeypatch.setattr(svc.threading, 'Thread', _ImmediateThread)

    def test_successful_job_writes_state(self, env, monkeypatch):
        self._run_synchronously(monkeypatch)
        archive = env['backups'] / 'blog_backup_x.zip'
        archive.write_bytes(b'1234')
        monkeypatch.setattr(svc, 'create_backup_archive', lambda: (archive, {
            'uploads': {'file_count': 3},
        }))

        job_id = svc.start_backup_job()

        job = svc.get_backup_job(job_id)
        assert job['state'] == 'success'
        assert job['archive_name'] == 'blog_backup_x.zip'
        assert job['file_count'] == 3

    def test_failed_job_records_error(self, env, monkeypatch):
        self._run_synchronously(monkeypatch)
        monkeypatch.setattr(svc, 'create_backup_archive',
                            lambda: (_ for _ in ()).throw(svc.BackupError('disk full')))

        job = svc.get_backup_job(svc.start_backup_job())

        assert job['state'] == 'error'
        assert 'disk full' in job['message']

    def test_update_missing_job_is_noop(self, env):
        svc._update_job('missing', state='success')

    def test_get_missing_job_returns_none(self, env):
        assert svc.get_backup_job('nope') is None


class TestListAndResolve:

    def test_list_backups_kinds_and_sorting(self, env):
        (env['backups'] / 'blog_backup_a.zip').write_bytes(b'1')
        (env['backups'] / 'pre_restore_b.zip').write_bytes(b'1')
        (env['backups'] / 'scheduled_backup_c.zip').write_bytes(b'1')
        (env['backups'] / 'readme.txt').write_bytes(b'1')

        kinds = {item['kind'] for item in svc.list_backups()}

        assert kinds == {'backup', 'safety', 'scheduled'}

    @pytest.mark.parametrize('name', ['', 'sub/dir.zip', 'notes.txt', 'other.zip'])
    def test_resolve_rejects_bad_names(self, env, name):
        with pytest.raises(svc.BackupError, match='无效的备份文件名'):
            svc.resolve_backup(name)

    def test_resolve_rejects_missing_file(self, env):
        with pytest.raises(svc.BackupError, match='备份文件不存在'):
            svc.resolve_backup('blog_backup_missing.zip')

    def test_delete_failure_wraps_oserror(self, env, monkeypatch):
        directory = env['backups'] / 'blog_backup_dir.zip'
        directory.mkdir()
        monkeypatch.setattr(svc, 'resolve_backup', lambda name: directory)

        with pytest.raises(svc.BackupError, match='删除备份失败'):
            svc.delete_backup('blog_backup_dir.zip')

    def test_prune_logs_undeletable_backups(self, env, monkeypatch):
        items = [{'name': 'scheduled_backup_old.zip', 'kind': 'scheduled', 'size': 1},
                 {'name': 'scheduled_backup_new.zip', 'kind': 'scheduled', 'size': 1}]
        monkeypatch.setattr(svc, 'list_scheduled_backups', lambda: items)
        (env['backups'] / 'scheduled_backup_old.zip').mkdir()

        deleted = svc.prune_scheduled_backups(keep=1)

        assert deleted == []


class TestSchedule:

    def test_due_without_history(self, monkeypatch):
        monkeypatch.setattr(svc, 'list_scheduled_backups', lambda: [])

        assert svc._scheduled_backup_due() == (True, None)

    def test_recent_backup_is_not_due(self, env, monkeypatch):
        recent = svc.datetime.now()
        monkeypatch.setattr(svc, 'list_scheduled_backups',
                            lambda: [{'created_at': recent}])

        due, next_due = svc._scheduled_backup_due()

        assert due is False
        assert next_due > recent

    def test_old_backup_is_due(self, env, monkeypatch):
        old = svc.datetime.now() - svc.timedelta(days=90)
        monkeypatch.setattr(svc, 'list_scheduled_backups',
                            lambda: [{'created_at': old}])

        assert svc._scheduled_backup_due()[0] is True

    def test_tick_disabled_returns_early(self, env, monkeypatch):
        monkeypatch.setattr(config, 'BACKUP_SCHEDULE_ENABLED', False)
        called = []
        monkeypatch.setattr(svc, 'run_scheduled_backup_if_due',
                            lambda: called.append(True))

        svc.run_scheduler_tick()

        assert called == []

    def test_tick_without_lock_returns(self, env, monkeypatch):
        from contextlib import contextmanager

        @contextmanager
        def _no_lock():
            yield None

        monkeypatch.setattr(svc, '_scheduler_lock', _no_lock)
        called = []
        monkeypatch.setattr(svc, 'run_scheduled_backup_if_due',
                            lambda: called.append(True))

        svc.run_scheduler_tick()

        assert called == []

    def test_tick_not_due_prunes(self, env, monkeypatch):
        from contextlib import contextmanager

        @contextmanager
        def _lock():
            yield object()

        monkeypatch.setattr(svc, '_scheduler_lock', _lock)
        monkeypatch.setattr(svc, 'run_scheduled_backup_if_due',
                            lambda: {'created': False})
        pruned = []
        monkeypatch.setattr(svc, 'prune_scheduled_backups',
                            lambda: pruned.append(True) or ['old.zip'])

        svc.run_scheduler_tick()

        assert pruned == [True]

    def test_tick_created_logs_operation(self, env, monkeypatch):
        from contextlib import contextmanager
        import backend.logger as logger_module

        @contextmanager
        def _lock():
            yield object()

        monkeypatch.setattr(svc, '_scheduler_lock', _lock)
        monkeypatch.setattr(svc, 'run_scheduled_backup_if_due', lambda: {
            'created': True, 'archive': 'a.zip', 'deleted': ['old.zip'],
        })
        logged = []
        monkeypatch.setattr(logger_module, 'log_operation',
                            lambda *a, **k: logged.append((a, k)))

        svc.run_scheduler_tick()

        assert logged and 'a.zip' in logged[0][0][3]

    def test_lock_falls_back_without_fcntl(self, env, monkeypatch):
        monkeypatch.setitem(sys.modules, 'fcntl', None)

        with svc._scheduler_lock() as lock:
            assert lock is None

    def test_lock_busy_returns_none(self, env, monkeypatch):
        import fcntl

        monkeypatch.setattr(fcntl, 'flock',
                            lambda *a, **k: (_ for _ in ()).throw(OSError('busy')))

        with svc._scheduler_lock() as lock:
            assert lock is None

    def test_lock_acquired_returns_handle(self, env):
        with svc._scheduler_lock() as lock:
            assert lock is not None

    def test_scheduler_loop_survives_tick_error(self, env, monkeypatch):
        class _StopLoop(Exception):
            pass

        calls = {'sleep': 0, 'tick': 0}

        def _sleep(seconds):
            calls['sleep'] += 1
            if calls['sleep'] >= 2:
                raise _StopLoop

        def _tick():
            calls['tick'] += 1
            raise RuntimeError('tick failed')

        # 只替换 backup 模块引用的 time，避免污染全局 time.sleep
        monkeypatch.setattr(svc, 'time', type('_Time', (), {'sleep': staticmethod(_sleep)}))
        monkeypatch.setattr(svc, 'run_scheduler_tick', _tick)

        with pytest.raises(_StopLoop):
            svc._scheduler_loop()

        assert calls == {'sleep': 2, 'tick': 1}

    def test_start_scheduler_only_once(self, env, monkeypatch):
        monkeypatch.setattr(svc, '_scheduler_started', False)
        started = []

        class _Thread:
            def __init__(self, target=None, name=None, daemon=None):
                self.name = name

            def start(self):
                started.append(True)

        monkeypatch.setattr(svc.threading, 'Thread', _Thread)

        first = svc.start_backup_scheduler()
        second = svc.start_backup_scheduler()

        assert first is not None
        assert second is None
        assert started == [True]


class TestMemberValidation:

    @pytest.mark.parametrize('name', ['', '/etc/passwd', 'a\\b', '../evil', 'a/../b'])
    def test_illegal_names_are_rejected(self, name):
        with pytest.raises(svc.BackupError):
            svc._validate_member_name(name)

    @pytest.mark.parametrize('name', [svc.MANIFEST_NAME, svc.DATABASE_ARCHIVE_PATH,
                                      'static/uploads/images/a.jpg'])
    def test_allowed_names_are_normalized(self, name):
        assert svc._validate_member_name(name) == name

    def test_forbidden_upload_suffix_is_rejected(self):
        with pytest.raises(svc.BackupError, match='不允许的文件类型'):
            svc._validate_member_name('static/uploads/evil.svg')

    def test_forbidden_suffix_is_allowed_for_directories(self):
        assert svc._validate_member_name('static/uploads/evil.svg/', is_dir=True) == \
            'static/uploads/evil.svg'

    def test_unknown_path_is_rejected(self):
        with pytest.raises(svc.BackupError, match='未知路径'):
            svc._validate_member_name('etc/passwd')


class TestInspectArchive:

    def _valid_entries(self):
        return [
            (svc.MANIFEST_NAME, _manifest()),
            (svc.DATABASE_ARCHIVE_PATH, b'db-bytes'),
        ]

    def test_missing_file(self, tmp_path):
        with pytest.raises(svc.BackupError, match='备份文件不存在'):
            svc.inspect_archive(tmp_path / 'nope.zip')

    def test_empty_file(self, tmp_path):
        empty = tmp_path / 'empty.zip'
        empty.write_bytes(b'')

        with pytest.raises(svc.BackupError, match='为空'):
            svc.inspect_archive(empty)

    def test_oversized_archive(self, tmp_path, monkeypatch):
        archive = _make_zip(tmp_path / 'big.zip', self._valid_entries())
        monkeypatch.setattr(svc, 'MAX_ARCHIVE_BYTES', 1)

        with pytest.raises(svc.BackupError, match='过大'):
            svc.inspect_archive(archive)

    def test_too_many_entries(self, tmp_path, monkeypatch):
        archive = _make_zip(tmp_path / 'many.zip', self._valid_entries())
        monkeypatch.setattr(svc, 'MAX_ARCHIVE_ENTRIES', 1)

        with pytest.raises(svc.BackupError, match='条目过多'):
            svc.inspect_archive(archive)

    def test_symlink_entry_is_rejected(self, tmp_path):
        link = zipfile.ZipInfo('static/uploads/link')
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive = _make_zip(tmp_path / 'link.zip', self._valid_entries() + [(None, link)])

        with pytest.raises(svc.BackupError, match='符号链接'):
            svc.inspect_archive(archive)

    @pytest.mark.filterwarnings('ignore:Duplicate name:UserWarning')
    def test_duplicate_entries_are_rejected(self, tmp_path):
        archive = _make_zip(tmp_path / 'dup.zip',
                            self._valid_entries() + [('static/uploads/a.jpg', b'1'),
                                                     ('static/uploads/a.jpg', b'2')])

        with pytest.raises(svc.BackupError, match='重复条目'):
            svc.inspect_archive(archive)

    def test_missing_manifest(self, tmp_path):
        archive = _make_zip(tmp_path / 'no-manifest.zip',
                            [(svc.DATABASE_ARCHIVE_PATH, b'db')])

        with pytest.raises(svc.BackupError, match='缺少 manifest'):
            svc.inspect_archive(archive)

    def test_missing_database(self, tmp_path):
        archive = _make_zip(tmp_path / 'no-db.zip', [(svc.MANIFEST_NAME, _manifest())])

        with pytest.raises(svc.BackupError, match='缺少数据库'):
            svc.inspect_archive(archive)

    def test_bad_manifest_json(self, tmp_path):
        archive = _make_zip(tmp_path / 'bad-json.zip',
                            [(svc.MANIFEST_NAME, '{not json'),
                             (svc.DATABASE_ARCHIVE_PATH, b'db')])

        with pytest.raises(svc.BackupError, match='格式错误'):
            svc.inspect_archive(archive)

    def test_wrong_format(self, tmp_path):
        archive = _make_zip(tmp_path / 'wrong-format.zip', [
            (svc.MANIFEST_NAME, _manifest(format='other')),
            (svc.DATABASE_ARCHIVE_PATH, b'db'),
        ])

        with pytest.raises(svc.BackupError, match='不是本系统'):
            svc.inspect_archive(archive)

    def test_bad_format_version(self, tmp_path):
        archive = _make_zip(tmp_path / 'bad-version.zip', [
            (svc.MANIFEST_NAME, _manifest(format_version='abc')),
            (svc.DATABASE_ARCHIVE_PATH, b'db'),
        ])

        with pytest.raises(svc.BackupError, match='版本错误'):
            svc.inspect_archive(archive)

    def test_future_format_version(self, tmp_path):
        archive = _make_zip(tmp_path / 'future.zip', [
            (svc.MANIFEST_NAME, _manifest(format_version=99)),
            (svc.DATABASE_ARCHIVE_PATH, b'db'),
        ])

        with pytest.raises(svc.BackupError, match='版本高于'):
            svc.inspect_archive(archive)

    def test_not_a_zip(self, tmp_path):
        broken = tmp_path / 'broken.zip'
        broken.write_bytes(b'not a zip')

        with pytest.raises(svc.BackupError, match='不是有效的 ZIP'):
            svc.inspect_archive(broken)

    def test_success_reports_sizes(self, tmp_path):
        archive = _make_zip(tmp_path / 'ok.zip', self._valid_entries() + [
            ('static/uploads/images/a.jpg', b'12345'),
        ])

        info = svc.inspect_archive(archive)

        assert info['upload_count'] == 1
        assert info['upload_bytes'] == 5
        assert info['database_size'] == len(b'db-bytes')


class TestRestoreHelpers:

    def test_validate_database_missing_and_empty(self, tmp_path):
        with pytest.raises(svc.BackupError, match='为空'):
            svc._validate_database_file(tmp_path / 'missing.db')

        empty = tmp_path / 'empty.db'
        empty.write_bytes(b'')
        with pytest.raises(svc.BackupError, match='为空'):
            svc._validate_database_file(empty)

    def test_validate_database_corrupted(self, tmp_path):
        broken = tmp_path / 'broken.db'
        broken.write_bytes(b'not a sqlite database at all')

        with pytest.raises(svc.BackupError):
            svc._validate_database_file(broken)

    def test_extract_uploads_skips_non_upload_entries(self, tmp_path):
        archive = _make_zip(tmp_path / 'a.zip', [
            (svc.MANIFEST_NAME, _manifest()),
            (svc.DATABASE_ARCHIVE_PATH, b'db'),
            ('static/uploads/images/a.jpg', b'1'),
            ('static/uploads/images/b.jpg', b'2'),
        ])
        destination = tmp_path / 'out'

        with zipfile.ZipFile(archive) as zf:
            count = svc._extract_uploads(zf, destination)

        assert count == 2
        assert (destination / 'images' / 'a.jpg').read_bytes() == b'1'

    def test_checkpoint_on_broken_database_only_warns(self, tmp_path, caplog):
        broken = tmp_path / 'broken.db'
        broken.write_bytes(b'garbage')

        svc._checkpoint_database(broken)

    def test_replace_path_exdev_directory(self, tmp_path, monkeypatch):
        source = tmp_path / 'src'
        source.mkdir()
        (source / 'file.txt').write_text('x')
        destination = tmp_path / 'dst'
        monkeypatch.setattr(svc.os, 'replace',
                            lambda *a, **k: (_ for _ in ()).throw(
                                OSError(errno.EXDEV, 'cross device')))

        svc._replace_path(source, destination)

        assert (destination / 'file.txt').read_text() == 'x'
        assert not source.exists()

    def test_replace_path_exdev_file(self, tmp_path, monkeypatch):
        source = tmp_path / 'src.txt'
        source.write_text('x')
        destination = tmp_path / 'dst.txt'
        monkeypatch.setattr(svc.os, 'replace',
                            lambda *a, **k: (_ for _ in ()).throw(
                                OSError(errno.EXDEV, 'cross device')))

        svc._replace_path(source, destination)

        assert destination.read_text() == 'x'
        assert not source.exists()

    def test_replace_path_other_oserror_propagates(self, tmp_path, monkeypatch):
        monkeypatch.setattr(svc.os, 'replace',
                            lambda *a, **k: (_ for _ in ()).throw(
                                OSError(errno.EACCES, 'denied')))

        with pytest.raises(OSError):
            svc._replace_path(tmp_path / 'a', tmp_path / 'b')

    def test_remove_sidecars_ignores_missing(self, tmp_path):
        db = tmp_path / 'db.sqlite'
        db.write_bytes(b'x')
        (tmp_path / 'db.sqlite-wal').write_bytes(b'x')

        svc._remove_sqlite_sidecars(db)

        assert not (tmp_path / 'db.sqlite-wal').exists()

    def test_apply_migrations_failure_is_reported(self, temp_db, monkeypatch):
        def _boom(verbose=False):
            raise RuntimeError('migration exploded')

        monkeypatch.setattr('backend.migrations.apply_migrations', _boom)

        result = svc._apply_migrations()

        assert result['failed'] == ['migration exploded']

    def test_rollback_database_restores_safety_backup(self, env, tmp_path):
        db = env['db']
        original = db.read_bytes()
        safety = _make_zip(tmp_path / 'safety.zip', [
            (svc.MANIFEST_NAME, _manifest()),
            (svc.DATABASE_ARCHIVE_PATH, original),
        ])
        db.write_bytes(original)
        working = tmp_path / 'working'
        working.mkdir()

        svc._rollback_database(safety, db, working)

        conn = sqlite3.connect(db)
        try:
            assert conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        finally:
            conn.close()

    def test_rollback_database_failure_is_swallowed(self, env, tmp_path, caplog):
        broken = tmp_path / 'broken.zip'
        broken.write_bytes(b'not a zip')

        svc._rollback_database(broken, env['db'], tmp_path)

        assert '数据库回滚失败' in caplog.text

    def test_restore_upload_failure_rolls_back_database(self, env, monkeypatch):
        archive, _ = svc.create_backup_archive()
        (env['uploads'] / 'images' / 'new.jpg').write_bytes(b'new')
        original_replace = svc._replace_path

        def _fake_replace(source, destination):
            if Path(source).name == 'uploads' and Path(destination).name == 'uploads':
                raise OSError('cannot replace uploads')
            return original_replace(source, destination)

        monkeypatch.setattr(svc, '_replace_path', _fake_replace)

        with pytest.raises(OSError, match='cannot replace uploads'):
            svc.restore_backup_archive(archive)

        assert any(item.name.startswith(svc.SAFETY_PREFIX)
                   for item in env['backups'].glob('*.zip'))
        conn = sqlite3.connect(env['db'])
        try:
            assert conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        finally:
            conn.close()
