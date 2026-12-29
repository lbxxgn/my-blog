"""日志配置：确保 INFO 控制台输出走 stdout（否则被 systemd 归入 error.log）。"""
import logging
import sys
from datetime import date, timedelta
from pathlib import Path

from flask import Flask

import backend.logger as log_module
from backend.logger import setup_logging


def _read(path):
    path = Path(path)
    return path.read_text(encoding='utf-8') if path.exists() else ''


def test_console_handler_targets_stdout():
    app = Flask(__name__)
    setup_logging(app)

    stream_handlers = [h for h in app.logger.handlers if type(h) is logging.StreamHandler]
    assert stream_handlers, '应存在控制台 StreamHandler'
    assert all(h.stream is sys.stdout for h in stream_handlers), \
        '控制台日志必须写 stdout，避免正常请求进入 StandardError/error.log'


def test_error_file_handler_exists():
    app = Flask(__name__)
    setup_logging(app)

    file_handlers = [
        h for h in app.logger.handlers
        if isinstance(h, logging.handlers.TimedRotatingFileHandler)
    ]
    assert file_handlers, '应存在错误日志文件处理器'
    # 其中至少有一个只接收 ERROR 及以上的错误日志文件处理器
    assert any(h.level == logging.ERROR for h in file_handlers)


def test_logs_are_routed_by_type():
    """INFO/WARNING 进 app.log，ERROR 进 error.log，SQL 只进 sql.log。"""
    app = Flask(__name__)
    setup_logging(app)

    logging.getLogger('backend.services.demo').info('demo-info')
    logging.getLogger('backend.services.demo').warning('demo-warning')
    logging.getLogger('backend.services.demo').error('demo-error')
    log_module.log_sql('demo_op', 'SELECT 1')
    log_module.log_login('alice')
    log_module.log_operation(1, 'alice', 'demo-action')

    app_text = _read(log_module.APP_LOG)
    error_text = _read(log_module.ERROR_LOG)
    sql_text = _read(log_module.SQL_LOG)

    assert 'demo-info' in app_text and 'demo-warning' in app_text
    assert 'demo-error' not in app_text
    assert 'demo-error' in error_text
    assert 'SELECT 1' in sql_text
    assert '应用启动' not in sql_text
    assert 'SUCCESS - 用户: alice' in _read(log_module.LOGIN_LOG)
    assert '操作: demo-action' in _read(log_module.OPERATION_LOG)


def test_cleanup_logs_removes_only_expired_rotated_files(tmp_path):
    old = tmp_path / 'error.log.2020-01-01'
    kept = tmp_path / f'error.log.{(date.today() - timedelta(days=1)).isoformat()}'
    manual = tmp_path / 'manual.log.2020-01-01'
    active = tmp_path / 'error.log'
    for path in (old, kept, manual, active):
        path.write_text('x', encoding='utf-8')

    removed = log_module.cleanup_logs(log_dir=tmp_path, retentions={'error.log': 90})

    assert removed == [old]
    assert not old.exists()
    assert kept.exists()
    assert manual.exists(), '未在保留策略中的文件不应被删除'
    assert active.exists(), '当前正在写入的日志文件不应被删除'


def test_cleanup_logs_dry_run_keeps_files(tmp_path):
    expired = tmp_path / 'sql.log.2020-01-01'
    expired.write_text('x', encoding='utf-8')

    removed = log_module.cleanup_logs(
        log_dir=tmp_path, retentions={'sql.log': 7}, dry_run=True
    )

    assert removed == [expired]
    assert expired.exists()


def test_retention_policy_can_be_overridden_by_env(monkeypatch):
    monkeypatch.setenv('LOG_RETENTION_SQL_DAYS', '3')

    assert log_module.get_log_retention_policy()['sql.log'] == 3


def test_cleanup_on_startup_can_be_disabled(monkeypatch):
    monkeypatch.setenv('LOG_CLEANUP_ON_STARTUP', '0')

    assert log_module.cleanup_on_startup_enabled() is False
