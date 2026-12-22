import os
import sys
import time
from datetime import timedelta
from pathlib import Path

# =============================================================================
# 路径配置
# =============================================================================

# Backend directory
BACKEND_DIR = Path(__file__).parent
# Project root directory (one level up from backend)
BASE_DIR = BACKEND_DIR.parent

# =============================================================================
# 环境变量加载
# =============================================================================
# 直接运行脚本（如 python -m backend.migrations）时不会经过 start.sh/systemd，
# 这里主动加载项目根目录的 .env；已存在的环境变量优先，不会被覆盖。
try:
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / '.env', override=False)
except ImportError:
    pass

# =============================================================================
# 安全配置
# =============================================================================

# Flask密钥（生产环境必须修改）
SECRET_KEY = os.environ.get('SECRET_KEY') or 'dev-secret-key-change-in-production'

# =============================================================================
# 数据库配置
# =============================================================================

# SQLite数据库路径
DATABASE_URL = os.environ.get('DATABASE_URL') or f'sqlite:///{BASE_DIR}/db/simple_blog.db'


def get_db_path():
    """获取数据库文件路径"""
    return DATABASE_URL.replace('sqlite:///', '')


def get_backup_path():
    """获取数据库备份路径（动态生成最新的备份文件）"""
    import glob

    db_dir = Path(get_db_path()).parent
    backup_files = glob.glob(str(db_dir / 'simple_blog.db.backup.*'))

    if backup_files:
        # 返回最新的备份文件
        latest_backup = max(backup_files)
        return latest_backup

    # 如果没有备份文件，返回默认路径
    return str(db_dir / 'simple_blog.db.backup.latest')

# =============================================================================
# 网站设置
# =============================================================================

# 网站名称（显示在导航栏和浏览器标签）
SITE_NAME = os.environ.get('SITE_NAME') or '我的博客'

# 网站描述（用于SEO和meta标签）
SITE_DESCRIPTION = os.environ.get('SITE_DESCRIPTION') or '一个简单的博客系统'

# 网站作者
SITE_AUTHOR = os.environ.get('SITE_AUTHOR') or '管理员'

# =============================================================================
# Passkey / WebAuthn 配置
# =============================================================================

# 在生产环境中，建议显式配置 PASSKEY_RP_ID 和 PASSKEY_ALLOWED_ORIGINS
PASSKEY_RP_NAME = os.environ.get('PASSKEY_RP_NAME') or SITE_NAME
PASSKEY_RP_ID = os.environ.get('PASSKEY_RP_ID') or ''
PASSKEY_ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get('PASSKEY_ALLOWED_ORIGINS', '').split(',')
    if origin.strip()
]

# 受信任设备的登录有效期（天）
REMEMBER_DEVICE_DAYS = int(os.environ.get('REMEMBER_DEVICE_DAYS', 90))
PERMANENT_SESSION_LIFETIME = timedelta(days=REMEMBER_DEVICE_DAYS)

# =============================================================================
# 文件上传配置
# =============================================================================

# 上传文件存储目录
UPLOAD_FOLDER = BASE_DIR / 'static' / 'uploads'
UPLOAD_FOLDER.mkdir(parents=True, exist_ok=True)

# 全量备份存放目录（可通过环境变量 BACKUP_DIR 覆盖）
BACKUP_DIR = Path(os.environ.get('BACKUP_DIR') or (BASE_DIR / 'backups'))

# 后台导出产物目录（可通过环境变量 EXPORT_DIR 覆盖；测试在 conftest 里指向临时目录）
EXPORT_DIR = Path(os.environ.get('EXPORT_DIR') or (BASE_DIR / 'exports'))

# 自动备份策略（默认每周一次，只保留最近 5 份自动备份）
BACKUP_SCHEDULE_ENABLED = (
    os.environ.get('BACKUP_SCHEDULE_ENABLED', 'True').lower() in ('true', '1', 'yes')
)
BACKUP_INTERVAL_DAYS = max(1, int(os.environ.get('BACKUP_INTERVAL_DAYS', 7)))
BACKUP_RETENTION_COUNT = max(1, int(os.environ.get('BACKUP_RETENTION_COUNT', 5)))
BACKUP_SCHEDULER_CHECK_MINUTES = max(
    1, int(os.environ.get('BACKUP_SCHEDULER_CHECK_MINUTES', 60))
)

# 允许的图片文件扩展名（包含 iPhone 的 HEIC/HEIF，以及 HDR 常用的 AVIF）
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp', 'heic', 'heif', 'avif'}

# 最大上传文件大小（100MB）
# 注意：这是全局限制，对单个请求生效
MAX_CONTENT_LENGTH = 100 * 1024 * 1024  # 100MB

# 单张图片上传上限（编辑器/移动端/知识库共用）
MAX_IMAGE_BYTES = int(os.environ.get('MAX_IMAGE_BYTES', 50 * 1024 * 1024))  # 50MB

# 图片像素尺寸上限（防解压炸弹式 DoS）
MAX_IMAGE_DIMENSION = int(os.environ.get('MAX_IMAGE_DIMENSION', 8192))

# =============================================================================
# CSRF保护配置
# =============================================================================

# 是否启用CSRF保护（默认启用）
WTF_CSRF_ENABLED = True

# CSRF令牌有效期（None表示永久有效）
WTF_CSRF_TIME_LIMIT = None

# 是否在HTTPS下严格检查CSRF令牌（HTTPS环境应设置为True）
WTF_CSRF_SSL_STRICT = False  # Set to True if using HTTPS

# =============================================================================
# 环境和调试配置
# =============================================================================

# 调试模式（开发环境设置为true，生产环境设置为false）
DEBUG = os.environ.get('DEBUG', 'False').lower() in ('true', '1', 'yes')

# 环境检测
IS_PRODUCTION = os.environ.get('FLASK_ENV') == 'production' or not DEBUG

# =============================================================================
# 密钥安全校验（生产环境必须配置强 SECRET_KEY，否则拒绝启动）
# =============================================================================
_DEFAULT_SECRET_KEY = 'dev-secret-key-change-in-production'
_INSECURE_SECRET_KEYS = {
    _DEFAULT_SECRET_KEY,
    '',  # 空字符串
    'change-this-to-a-random-secret-key-in-production',  # .env.example 占位符
}
# 测试环境（pytest）与 CLI 工具（迁移等）豁免，避免影响测试套件/运维脚本
_IS_TESTING = os.environ.get('TESTING') == '1' or 'pytest' in sys.modules
_SKIP_SECRET_KEY_CHECK = os.environ.get('SKIP_SECRET_KEY_CHECK') == '1'

if (IS_PRODUCTION and not _IS_TESTING and not _SKIP_SECRET_KEY_CHECK
        and SECRET_KEY in _INSECURE_SECRET_KEYS):
    raise RuntimeError(
        '\n' + '=' * 70 +
        '\n SECURITY ERROR: 检测到生产环境使用默认/弱 SECRET_KEY，已拒绝启动。' +
        '\n' +
        '\n 请在 .env 中设置随机密钥：' +
        '\n   python3 -c "import secrets; print(secrets.token_hex(32))"' +
        '\n   将输出写入 SECRET_KEY=... 后重启服务。' +
        '\n' + '=' * 70
    )

# =============================================================================
# 会话安全配置
# =============================================================================
# 注意：SESSION_COOKIE_SECURE should only be True if using HTTPS
# Set FORCE_HTTPS environment variable to True if you have HTTPS enabled
FORCE_HTTPS = os.environ.get('FORCE_HTTPS', 'False').lower() in ('true', '1', 'yes')

if IS_PRODUCTION and not FORCE_HTTPS and not _IS_TESTING and not _SKIP_SECRET_KEY_CHECK:
    print(
        'WARNING: 生产环境未启用 FORCE_HTTPS，session cookie 不会带 Secure 标记；'
        '如已配置 HTTPS，请在 .env 中设置 FORCE_HTTPS=True。',
        file=sys.stderr,
    )

if IS_PRODUCTION and FORCE_HTTPS:
    # Production with HTTPS
    SESSION_COOKIE_SECURE = True  # Only send cookies over HTTPS
    SESSION_COOKIE_HTTPONLY = True  # Prevent JavaScript access to cookies
    SESSION_COOKIE_SAMESITE = 'Lax'  # CSRF protection for cookies
else:
    # Development or Production without HTTPS
    SESSION_COOKIE_SECURE = False  # Allow cookies over HTTP
    SESSION_COOKIE_HTTPONLY = True  # Prevent JavaScript access to cookies
    SESSION_COOKIE_SAMESITE = 'Lax'  # CSRF protection for cookies

# =============================================================================
# 静态资源优化配置
# =============================================================================

# 是否启用资源压缩
USE_MINIFIED_ASSETS = os.environ.get('USE_MINIFIED_ASSETS', 'True').lower() in ('true', '1', 'yes')

# 静态资源构建版本号
ASSET_BUILD_VERSION = os.environ.get('ASSET_BUILD_VERSION', str(int(time.time())))

# =============================================================================
# AI功能配置
# =============================================================================

# AI默认配置
AI_DEFAULT_PROVIDER = os.environ.get('AI_DEFAULT_PROVIDER') or 'dashscope'
AI_DEFAULT_MODEL = os.environ.get('AI_DEFAULT_MODEL') or 'qwen-turbo'

# AI功能限流（每小时最大请求次数）
AI_RATE_LIMIT_PER_HOUR = int(os.environ.get('AI_RATE_LIMIT_PER_HOUR', 10))

# AI内容截断长度（字符数）
AI_CONTENT_MAX_LENGTH = int(os.environ.get('AI_CONTENT_MAX_LENGTH', 500))

# 是否启用AI历史记录（默认启用）
AI_HISTORY_ENABLED = os.environ.get('AI_HISTORY_ENABLED', 'True').lower() in ('true', '1', 'yes')

# AI 请求超时（秒）与重试次数，避免单个请求长期占用 worker
AI_REQUEST_TIMEOUT = float(os.environ.get('AI_REQUEST_TIMEOUT', 60))
AI_REQUEST_MAX_RETRIES = int(os.environ.get('AI_REQUEST_MAX_RETRIES', 1))

# 启动时自动执行待应用迁移（生产默认开启）
AUTO_MIGRATE = os.environ.get('AUTO_MIGRATE', 'True' if IS_PRODUCTION else 'False').lower() in ('true', '1', 'yes')

# 是否信任反向代理的 X-Forwarded-* 头（Nginx 部署时开启）
TRUST_PROXY_HEADERS = os.environ.get('TRUST_PROXY_HEADERS', 'False').lower() in ('true', '1', 'yes')

