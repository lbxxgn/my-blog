"""API Key 签发服务：供 Flask CLI 与仓库内的命令行包装脚本共用。"""

__all__ = ['ApiKeyUserError', 'issue_api_key_for_username']


class ApiKeyUserError(ValueError):
    """用户名无效、用户不存在或用户已停用时抛出。"""


def issue_api_key_for_username(username):
    """为指定活跃用户生成新 API Key，返回 user_id、username 与仅显示一次的明文密钥。

    数据库连接遵循 backend.config（加载项目根目录 .env，并尊重环境变量 DATABASE_URL），
    不按调用脚本所在目录猜测数据库位置。
    """
    from backend.models import generate_api_key, get_user_by_username

    clean_username = str(username or '').strip()
    if not clean_username:
        raise ApiKeyUserError('用户名不能为空')
    user = get_user_by_username(clean_username)
    if not user:
        raise ApiKeyUserError(f"用户 '{clean_username}' 不存在")
    if not user.get('is_active', 1):
        raise ApiKeyUserError(f"用户 '{clean_username}' 已停用，无法生成 API Key")

    api_key = generate_api_key(user['id'])
    return {
        'user_id': user['id'],
        'username': user['username'],
        'api_key': api_key,
    }
