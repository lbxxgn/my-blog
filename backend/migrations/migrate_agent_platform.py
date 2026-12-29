"""个人智能体平台（034）：模型分层与推送配置、agent_runs 审计、提醒与定时触发幂等记录。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction
from backend.utils.sqlite_schema import add_columns_if_missing, table_exists

TABLES = [
    '''
    CREATE TABLE IF NOT EXISTS agent_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        trace_id TEXT NOT NULL,
        run_type TEXT NOT NULL DEFAULT 'chat',
        model TEXT,
        provider TEXT,
        input_tokens INTEGER NOT NULL DEFAULT 0,
        output_tokens INTEGER NOT NULL DEFAULT 0,
        cached_tokens INTEGER NOT NULL DEFAULT 0,
        reasoning_tokens INTEGER NOT NULL DEFAULT 0,
        cost REAL,
        currency TEXT,
        latency_ms INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'ok',
        error TEXT,
        tool_calls_json TEXT NOT NULL DEFAULT '[]',
        meta_json TEXT NOT NULL DEFAULT '{}',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    ''',
    '''
    CREATE INDEX IF NOT EXISTS idx_agent_runs_user_created
        ON agent_runs(user_id, created_at DESC, id DESC)
    ''',
    '''
    CREATE INDEX IF NOT EXISTS idx_agent_runs_trace
        ON agent_runs(trace_id)
    ''',
    '''
    CREATE TABLE IF NOT EXISTS agent_reminders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        content TEXT NOT NULL,
        remind_at TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        source TEXT NOT NULL DEFAULT 'chat',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        sent_at TEXT
    )
    ''',
    '''
    CREATE INDEX IF NOT EXISTS idx_agent_reminders_user_status_time
        ON agent_reminders(user_id, status, remind_at)
    ''',
    '''
    CREATE TABLE IF NOT EXISTS agent_schedule_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        schedule_type TEXT NOT NULL,
        run_key TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'queued',
        detail TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(user_id, schedule_type, run_key)
    )
    ''',
]


def migrate():
    with transaction() as conn:
        if table_exists(conn, 'companion_settings'):
            add_columns_if_missing(conn, 'companion_settings', [
                ('fast_model', "TEXT NOT NULL DEFAULT ''"),
                ('reason_model', "TEXT NOT NULL DEFAULT ''"),
                ('asr_model', "TEXT NOT NULL DEFAULT ''"),
                ('asr_base_url', "TEXT NOT NULL DEFAULT ''"),
                ('notify_provider', "TEXT NOT NULL DEFAULT ''"),
                ('notify_webhook_url', "TEXT NOT NULL DEFAULT ''"),
                ('notify_telegram_chat_id', "TEXT NOT NULL DEFAULT ''"),
                ('morning_briefing_enabled', 'INTEGER NOT NULL DEFAULT 0'),
                ('morning_briefing_time', "TEXT NOT NULL DEFAULT '07:30'"),
                ('evening_review_enabled', 'INTEGER NOT NULL DEFAULT 0'),
                ('evening_review_time', "TEXT NOT NULL DEFAULT '22:00'"),
                ('weekly_audit_enabled', 'INTEGER NOT NULL DEFAULT 0'),
            ])
        for statement in TABLES:
            conn.execute(statement)
    print('✅ 个人智能体平台（034）数据表与配置字段已就绪')
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '个人智能体平台配置与审计表 - 数据库迁移'))
