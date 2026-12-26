"""用户多供应商 AI 配置（029）：新建 user_ai_providers 并从 users 迁移现有单配置。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction
from backend.utils.sqlite_schema import table_columns, table_exists


CREATE_PROVIDERS_TABLE = '''
    CREATE TABLE IF NOT EXISTS user_ai_providers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        provider TEXT NOT NULL,
        api_key TEXT,
        base_url TEXT,
        model TEXT NOT NULL DEFAULT '',
        is_active BOOLEAN NOT NULL DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(user_id, provider),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )
'''

MIGRATE_LEGACY_SQL = '''
    INSERT OR IGNORE INTO user_ai_providers
        (user_id, provider, api_key, base_url, model, is_active)
    SELECT
        id,
        LOWER(COALESCE(NULLIF(TRIM(ai_provider), ''), 'dashscope')),
        ai_api_key,
        NULLIF(TRIM(COALESCE(ai_base_url, '')), ''),
        COALESCE(NULLIF(TRIM(ai_model), ''), 'qwen-turbo'),
        1
    FROM users
    WHERE (ai_api_key IS NOT NULL AND TRIM(ai_api_key) != '')
       OR (ai_base_url IS NOT NULL AND TRIM(ai_base_url) != '')
       OR (ai_provider IS NOT NULL
           AND TRIM(ai_provider) != ''
           AND LOWER(TRIM(ai_provider)) != 'dashscope')
       OR (ai_model IS NOT NULL
           AND TRIM(ai_model) != ''
           AND TRIM(ai_model) != 'qwen-turbo')
'''


def migrate():
    with transaction() as conn:
        conn.execute(CREATE_PROVIDERS_TABLE)
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_user_ai_providers_user '
            'ON user_ai_providers(user_id, updated_at DESC)'
        )
        conn.execute(
            'CREATE UNIQUE INDEX IF NOT EXISTS idx_user_ai_providers_active '
            'ON user_ai_providers(user_id) WHERE is_active = 1'
        )

        legacy_columns = {'ai_provider', 'ai_model', 'ai_api_key', 'ai_base_url'}
        if (table_exists(conn, 'users')
                and legacy_columns <= set(table_columns(conn, 'users'))):
            conn.execute(MIGRATE_LEGACY_SQL)

    print('✅ 用户多供应商 AI 配置（029）已就绪')
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '用户多供应商 AI 配置 - 数据库迁移'))