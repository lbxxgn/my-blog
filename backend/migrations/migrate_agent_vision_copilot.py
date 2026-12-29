"""智能体第三梯队（039）：视觉多模态开关与编辑器 Agent 副驾驶支撑字段。

companion_settings.vision_enabled：
- 'auto'（默认）：按对话模型名称识别多模态能力（qwen-vl / gpt-4o / gpt-4.1 / gpt-5 / claude-3+ / gemini-* 等自动开启）；
- 'on'：强制开启图片输入（适合用户自定义名称但实际支持多模态的模型）；
- 'off'：始终关闭图片输入。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction
from backend.utils.sqlite_schema import add_columns_if_missing, table_exists


def migrate():
    with transaction() as conn:
        if table_exists(conn, 'companion_settings'):
            add_columns_if_missing(conn, 'companion_settings', [
                ('vision_enabled', "TEXT NOT NULL DEFAULT 'auto'"),
            ])
    print('✅ 039 视觉多模态开关与编辑器副驾驶设置迁移完成')
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '视觉多模态与编辑器副驾驶（039）- 数据库迁移'))
