"""媒体路径规范化。

数据库（尤其是 ``optimized_images``）里的图片路径统一存「相对项目根目录
``BASE_DIR`` 的 POSIX 路径」，例如::

    static/uploads/images/20260101_120000_ab12cd34.jpg
    static/uploads/optimized/ab12cd34_medium.webp

历史数据里存的是绝对路径（项目从 ``simple-blog`` 迁到 ``my-blog`` 后，
52 条记录全部指向旧目录导致优化图匹配不上）；本模块负责把绝对路径、
``/static/...`` URL、旧目录路径统一折算成规范形式，并在读取时还原成
磁盘绝对路径。

不在项目目录内的绝对路径原样保留（例如测试里 monkeypatch 到 /tmp 的上传目录）。
"""

from pathlib import Path

from backend.config import BASE_DIR

__all__ = [
    'to_storage_path',
    'storage_path_to_abs',
    'storage_path_to_url',
    'project_relative_path',
]


def _base_dir_str():
    return str(BASE_DIR).replace('\\', '/').rstrip('/')


def to_storage_path(path):
    """把任意历史写法的路径折算为存储格式（相对 BASE_DIR 的 POSIX 路径）。

    可接受：
    - 绝对路径（当前项目目录或旧项目目录，只要包含 ``static/uploads/``）
    - ``/static/uploads/...`` URL
    - 已经规范好的 ``static/uploads/...``
    - ``uploads/...``（旧写法）
    - 不在项目内、也不含 uploads 段的绝对路径 -> 原样返回
    """
    raw = str(path or '').strip()
    if not raw:
        return ''
    s = raw.replace('\\', '/').split('?', 1)[0]

    base = _base_dir_str()
    if s.startswith(base + '/'):
        return s[len(base) + 1:]

    marker = '/static/uploads/'
    idx = s.rfind(marker)
    if idx != -1:
        return 'static/uploads/' + s[idx + len(marker):].lstrip('/')

    if s.startswith('static/uploads/'):
        return s
    if s.startswith('/static/uploads/'):
        return s[1:]
    if s.startswith('uploads/'):
        return 'static/' + s
    if s.startswith('/uploads/'):
        return 'static' + s

    # 其余绝对路径（如测试中的 /tmp 上传目录）原样保留，保证能往返
    if s.startswith('/'):
        return s
    return s


def storage_path_to_abs(path):
    """存储格式 -> 磁盘绝对路径（Path）。绝对路径原样返回。"""
    rel = to_storage_path(path)
    if not rel:
        return None
    p = Path(rel)
    if p.is_absolute():
        return p
    return Path(BASE_DIR) / p


def storage_path_to_url(path):
    """存储格式 -> 站内可访问 URL（/static/uploads/...）；无法识别返回 None。"""
    rel = to_storage_path(path)
    if not rel:
        return None
    if rel.startswith('/'):
        return None
    return '/' + rel.lstrip('/')


def project_relative_path(abs_path):
    """把项目内的绝对路径转成相对 BASE_DIR 的 POSIX 路径；项目外返回 None。"""
    raw = str(abs_path or '').strip()
    if not raw:
        return None
    s = raw.replace('\\', '/')
    base = _base_dir_str()
    if s.startswith(base + '/'):
        return s[len(base) + 1:]
    return None