"""P1-5 回归：只读 Flask CLI / 脚本 import 不得启动后台 worker 抢走生产任务。"""
import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _make_db_with_pending_task(tmp_path):
    db_path = tmp_path / 'prod_like.db'
    # 先用 Flask app 的迁移把完整 schema 建好（在测试内以 TESTING=1 建表）
    env = os.environ.copy()
    env.pop('TESTING', None)
    env.update({
        'BACKGROUND_WORKERS_DISABLED': '1',
        'DATABASE_URL': f'sqlite:///{db_path}',
        'SECRET_KEY': 'test-secret-key-0123456789abcdef',
        'SKIP_SECRET_KEY_CHECK': '1',
        'LOG_DIR': str(tmp_path / 'logs'),
        'EXPORT_DIR': str(tmp_path / 'exports'),
    })
    subprocess.run(
        [sys.executable, '-c',
         'from backend.models import init_db; init_db(); '
         'from backend.migrations import apply_migrations; '
         'applied, skipped, failed = apply_migrations(verbose=False); '
         'assert not failed, failed'],
        cwd=PROJECT_ROOT, env=env, check=True, capture_output=True, timeout=90,
    )

    now = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
    past = (datetime.utcnow() - timedelta(minutes=5)).strftime('%Y-%m-%d %H:%M:%S')
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "INSERT INTO background_tasks (kind, payload, status, run_after, attempts, max_attempts, created_at, updated_at) "
            "VALUES ('ai_title', ?, 'pending', ?, 0, 3, ?, ?)",
            (json.dumps({'post_id': 999, 'content': '测试任务内容', 'user_id': 1}), past, now, now),
        )
        conn.commit()
        task_id = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
    finally:
        conn.close()
    return db_path, task_id


def _run_real_cli(db_path, tmp_path, args):
    """关键：刻意移除 TESTING 与 BACKGROUND_WORKERS_DISABLED，还原真实运维执行环境。"""
    env = os.environ.copy()
    for key in ('TESTING', 'BACKGROUND_WORKERS_DISABLED', 'START_BACKGROUND_WORKERS', 'FLASK_RUN_FROM_CLI'):
        env.pop(key, None)
    env.update({
        'DATABASE_URL': f'sqlite:///{db_path}',
        'SECRET_KEY': 'test-secret-key-0123456789abcdef',
        'ADMIN_USERNAME': 'admin',
        'ADMIN_PASSWORD': 'CliPass12345',
        'LOG_DIR': str(tmp_path / 'logs_cli'),
        'EXPORT_DIR': str(tmp_path / 'exports_cli'),
        'PYTHONPATH': str(PROJECT_ROOT),
    })
    return subprocess.run(
        [sys.executable, '-m', 'flask', '--app', 'backend.app', *args],
        cwd=PROJECT_ROOT, env=env, capture_output=True, text=True, timeout=90,
    )


@pytest.mark.parametrize('cli_args', [
    ['routes'],
    ['init'],
    ['generate-api-key', '--username', 'admin'],
])
def test_flask_cli_never_claims_pending_tasks(cli_args, tmp_path):
    db_path, task_id = _make_db_with_pending_task(tmp_path)
    init_proc = _run_real_cli(db_path, tmp_path, ['init'])
    assert init_proc.returncode == 0, init_proc.stderr
    proc = _run_real_cli(db_path, tmp_path, cli_args)
    assert proc.returncode == 0, f'{cli_args} failed:\n{proc.stdout}\n{proc.stderr}'

    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute('SELECT status, attempts FROM background_tasks WHERE id = ?', (task_id,)).fetchone()
    finally:
        conn.close()
    assert row == ('pending', 0), f'CLI {cli_args} 偷跑了后台任务: {row}'
    assert '调度器已启动' not in (proc.stdout + proc.stderr)


def test_script_import_without_server_context_does_not_start_workers(tmp_path):
    db_path, task_id = _make_db_with_pending_task(tmp_path)
    env = os.environ.copy()
    for key in ('TESTING', 'BACKGROUND_WORKERS_DISABLED', 'START_BACKGROUND_WORKERS', 'FLASK_RUN_FROM_CLI'):
        env.pop(key, None)
    env.update({
        'DATABASE_URL': f'sqlite:///{db_path}',
        'SECRET_KEY': 'test-secret-key-0123456789abcdef',
        'PYTHONPATH': str(PROJECT_ROOT),
        'LOG_DIR': str(tmp_path / 'logs_script'),
        'EXPORT_DIR': str(tmp_path / 'exports_script'),
    })
    proc = subprocess.run(
        [sys.executable, '-c', 'import backend.app; assert not backend.app._background_started'],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr

    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute('SELECT status FROM background_tasks WHERE id = ?', (task_id,)).fetchone()
    finally:
        conn.close()
    assert row == ('pending',)


def test_background_worker_decision_for_gunicorn_and_explicit_flags(monkeypatch):
    from backend import app as app_module

    monkeypatch.delenv('TESTING', raising=False)
    monkeypatch.delenv('BACKGROUND_WORKERS_DISABLED', raising=False)
    monkeypatch.delenv('FLASK_RUN_FROM_CLI', raising=False)
    monkeypatch.delenv('START_BACKGROUND_WORKERS', raising=False)

    # 模拟 gunicorn 进程环境（设置 SERVER_SOFTWARE）
    monkeypatch.setenv('SERVER_SOFTWARE', 'gunicorn/25.0.0')
    assert app_module._is_web_server_runtime() is True

    # 非服务器脚本环境
    monkeypatch.setenv('SERVER_SOFTWARE', '')
    monkeypatch.setattr(app_module, '__name__', 'backend.app')
    monkeypatch.delitem(app_module.sys.modules, 'gunicorn', raising=False)
    assert app_module._is_web_server_runtime() is False

    # 自定义 WSGI 容器可显式开启 START_BACKGROUND_WORKERS=1（这里直接验证决策分支）
    monkeypatch.setenv('START_BACKGROUND_WORKERS', '1')
    monkeypatch.setenv('BACKGROUND_WORKERS_DISABLED', '1')
    assert app_module._should_start_background_worker() is False
