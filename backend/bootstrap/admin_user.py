"""首次部署时创建管理员账号。

凭据只能来自环境变量；密码策略比用户自助改密更严（至少 12 位）。
"""

import logging
import os
import re
import sys

from werkzeug.security import generate_password_hash

from backend.models import create_user, get_db_context, get_user_by_username

logger = logging.getLogger(__name__)

__all__ = ['create_admin_user', 'ensure_admin_user_initialized']

MIN_ADMIN_PASSWORD_LENGTH = 12

# 常见弱密码（含 .env.example 历史示例值）
WEAK_ADMIN_PASSWORDS = frozenset({
    'password',
    'admin123',
    '123456789012',
    'password123',
    'yoursecretpassword123!',
})

_MISSING_ENV_MESSAGE = (
    '\n' + '=' * 70 +
    '\n SECURITY ERROR: ADMIN_USERNAME and ADMIN_PASSWORD must be set!' +
    '\n' +
    '\n To set up the admin user, export these environment variables:' +
    "\n   export ADMIN_USERNAME='your_username'" +
    "\n   export ADMIN_PASSWORD='your_secure_password'" +
    '\n' +
    '\n Password requirements:' +
    '\n - At least 12 characters long' +
    '\n - Must contain uppercase and lowercase letters' +
    '\n - Must contain at least one digit' +
    '\n' +
    '=' * 70
)


def _validate_admin_password(password):
    if len(password) < MIN_ADMIN_PASSWORD_LENGTH:
        raise ValueError('ADMIN_PASSWORD must be at least 12 characters long')
    if not re.search(r'[A-Z]', password):
        raise ValueError('ADMIN_PASSWORD must contain at least one uppercase letter')
    if not re.search(r'[a-z]', password):
        raise ValueError('ADMIN_PASSWORD must contain at least one lowercase letter')
    if not re.search(r'\d', password):
        raise ValueError('ADMIN_PASSWORD must contain at least one digit')
    if password.lower() in WEAK_ADMIN_PASSWORDS:
        raise ValueError('ADMIN_PASSWORD is too common. Please use a stronger password.')


def create_admin_user():
    """按环境变量创建管理员；已存在时仅提示，不修改密码。"""
    username = os.environ.get('ADMIN_USERNAME')
    password = os.environ.get('ADMIN_PASSWORD')

    if not username or not password:
        raise ValueError(_MISSING_ENV_MESSAGE)

    _validate_admin_password(password)

    if get_user_by_username(username):
        print(f'ℹ Admin user already exists: {username}')
        return

    user_id = create_user(username, generate_password_hash(password), role='admin')
    if user_id:
        print(f'✓ Created admin user: {username}')
    else:
        print('✗ Failed to create admin user')


def _is_test_runtime(app):
    return bool(
        app.config.get('TESTING')
        or os.environ.get('TESTING') == '1'
        or 'pytest' in sys.modules
    )


def ensure_admin_user_initialized(app):
    """非测试环境下，若数据库为空库则根据环境变量初始化管理员。

    背景：gunicorn / systemd 直接加载 ``backend.app:app``，不会执行 ``__main__``
    中的 ``create_admin_user()``，导致按文档配置 ``ADMIN_PASSWORD`` 后无人可登录。

    安全与兼容约束：
    - 测试环境绝不自动创建（测试夹具自行管理用户）；
    - 仅当 ``users`` 表完全为空（0 个用户）时才创建，绝不修改已有账号或密码；
    - 已配置 ``ADMIN_PASSWORD`` 但强度不合规时 fail-fast，避免带着弱口令上线；
    - 未配置 ``ADMIN_PASSWORD`` 时给出醒目指引日志并正常启动（方便只读工具/恢复场景）。
    """
    if _is_test_runtime(app):
        return False

    try:
        with get_db_context() as conn:
            table_row = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='users'"
            ).fetchone()
            if not table_row:
                logger.warning('users 表尚未创建（可能未启用自动迁移），跳过管理员初始化')
                return False
            count_row = conn.execute('SELECT COUNT(*) AS n FROM users').fetchone()
            user_count = int(count_row['n'] if isinstance(count_row, dict) or hasattr(count_row, 'keys') else count_row[0])
    except Exception as exc:
        logger.warning('检查管理员账号状态失败，跳过自动初始化: %s', exc)
        return False

    if user_count > 0:
        return False

    password = os.environ.get('ADMIN_PASSWORD')
    username = os.environ.get('ADMIN_USERNAME', '').strip() or 'admin'

    if not password:
        msg = (
            '数据库中没有任何用户账号。如需登录后台，请在 .env 中配置 '
            'ADMIN_USERNAME / ADMIN_PASSWORD（至少12位，含大小写字母和数字）后重启，'
            '或手动执行：flask --app backend.app init'
        )
        logger.warning(msg)
        print('SECURITY WARNING: ' + msg, file=sys.stderr, flush=True)
        return False

    if not os.environ.get('ADMIN_USERNAME'):
        os.environ['ADMIN_USERNAME'] = username

    try:
        create_admin_user()
    except ValueError as exc:
        raise RuntimeError(f'首次部署自动创建管理员失败：{exc}') from exc

    if not get_user_by_username(username):
        raise RuntimeError(f'首次部署自动创建管理员失败：未能写入账号 {username}')

    logger.info('已在空数据库中自动初始化管理员账号: %s', username)
    return True
