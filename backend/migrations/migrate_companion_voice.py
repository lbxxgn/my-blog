"""伴侣自然对话（023）：可自定义人设语气、思考强度档位与伴侣专用对话模型。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction
from backend.utils.sqlite_schema import add_columns_if_missing, table_exists


def migrate():
    with transaction() as conn:
        if table_exists(conn, 'companion_settings'):
            add_columns_if_missing(conn, 'companion_settings', [
                ('persona_prompt', "TEXT NOT NULL DEFAULT ''"),
                ('chat_thinking_level', "TEXT NOT NULL DEFAULT 'auto'"),
                ('chat_model', "TEXT NOT NULL DEFAULT ''"),
            ])
    print('✅ 伴侣自然对话（023）配置字段已就绪')
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '伴侣自然对话配置 - 数据库迁移'))
