"""供应商 API 密钥（030）：为 ai_providers 增加加密存储的 api_key 列。"""

from backend.utils.sqlite_schema import add_columns_if_missing

from ._utils import transaction

VERSION = '030_ai_provider_api_key'


def migrate():
    with transaction() as db:
        add_columns_if_missing(db, 'ai_providers', [
            ('api_key', 'TEXT'),
        ])
