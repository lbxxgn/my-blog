"""移除内置「自定义 (OpenAI 兼容)」供应商（032）。

需要接入其它 OpenAI 兼容服务时，直接在「AI 供应商」用「新增供应商」创建即可，
不再单独预置一个无模型的 custom 条目。
"""

from ._utils import transaction

VERSION = '032_remove_custom_provider'


def migrate():
    with transaction() as db:
        rows = db.execute(
            "SELECT id FROM ai_providers WHERE slug = 'custom' AND is_builtin = 1"
        ).fetchall()
        for row in rows:
            provider_id = row[0]
            # 若仍有用户停留在该无模型默认项上，回退到默认供应商避免配置失效
            db.execute(
                "UPDATE users SET ai_provider = 'dashscope', ai_model = NULL, "
                "ai_base_url = NULL, updated_at = CURRENT_TIMESTAMP "
                "WHERE ai_provider = 'custom'"
            )
            db.execute('DELETE FROM ai_models WHERE provider_id = ?', (provider_id,))
            db.execute('DELETE FROM ai_providers WHERE id = ?', (provider_id,))
