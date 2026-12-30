"""模型固定温度（041）：为 ai_models 增加 temperature 列。

- NULL：跟随各功能场景的默认温度（如摘要 0.5、续写 0.8、整理 0.2 等）；
- 0~2 数值：该模型所有场景都强制使用此温度（例如火山方舟上的部分 Kimi 模型仅允许 temperature=1）。

同时对已存在的火山方舟 `kimi-k3.2-*` 模型回填 temperature=1，避免升级后立即报错。
"""

from backend.utils.sqlite_schema import add_columns_if_missing, table_exists

from ._utils import transaction

VERSION = '041_ai_model_temperature'


def migrate():
    with transaction() as conn:
        if not table_exists(conn, 'ai_models'):
            return
        add_columns_if_missing(conn, 'ai_models', [
            ('temperature', 'REAL'),
        ])
        conn.execute("""
            UPDATE ai_models SET temperature = 1
            WHERE temperature IS NULL
              AND lower(model_id) LIKE 'kimi-k3.2%'
              AND provider_id IN (
                  SELECT id FROM ai_providers
                  WHERE lower(COALESCE(base_url, '')) LIKE '%volces.com%'
              )
        """)
