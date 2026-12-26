"""撤掉用户级多供应商密钥表（031）：供应商密钥统一由 ai_providers.api_key 管理。"""

from ._utils import transaction

VERSION = '031_drop_user_ai_providers'


def migrate():
    with transaction() as db:
        db.execute('DROP TABLE IF EXISTS user_ai_providers')
