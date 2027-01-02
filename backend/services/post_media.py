"""文章图片优化 URL、正文响应式图片处理与卡片/JSON 序列化服务。

由 backend/routes/blog/__init__.py 迁出（纯代码归位）。博客路由、后台与模板均可直接
依赖本模块，不再通过路由包 __init__.py 共享十几个实现函数。
"""

import logging
import os
import re

from flask import current_app, has_app_context

from backend.config import BASE_DIR
from backend.models.db import get_db_context
from backend.utils.hdr import hdr_master_path_for, hdr_mime_type
from backend.utils.media_paths import to_storage_path

logger = logging.getLogger(__name__)

IMAGE_SRC_PATTERN = re.compile(r'<img[^>]+src=["\']([^"\']+)["\']', re.IGNORECASE)

IMG_TAG_SRC_REWRITE_PATTERN = re.compile(r'(<img[^>]+src=["\'])([^"\']+)(["\'])', re.IGNORECASE)

IMG_LOADING_ATTR_PATTERN = re.compile(r'<img(?![^>]*\bloading=)([^>]*)>', re.IGNORECASE)

MEDIA_PARAGRAPH_PATTERN = re.compile(
    r'<p>(\s*(?:<a\b[^>]*>\s*)?<img\b[^>]*>(?:\s*</a>)?\s*)</p>',
    re.IGNORECASE
)

OPTIMIZED_URL_RE = re.compile(
    r'/uploads/optimized/([a-f0-9]{6,})_(?:thumbnail|medium|large|feed)\.webp',
    re.IGNORECASE
)

OPTIMIZED_SIZE_FALLBACK = ('large', 'feed', 'medium', 'thumbnail')

OPTIMIZED_SRCSET_SIZES = ('medium', 'large', 'feed')

PANORAMA_MIN_RATIO = 2.2

PANORAMA_MIN_WIDTH = 1000

IMG_TAG_PATTERN = re.compile(r'<img\b[^>]*>', re.IGNORECASE)

IMG_SRC_ATTR_PATTERN = re.compile(r'\bsrc=["\']([^"\']+)["\']', re.IGNORECASE)

def _optimized_abs_to_url(abs_path, project_root):
    """把优化图路径（相对项目根目录的存储路径，或历史绝对路径）转成可访问的 /static URL；
    越界或文件不存在则返回 None。"""
    try:
        rel = to_storage_path(abs_path)
        if not rel or rel.startswith('/'):
            return None
        root = os.path.normpath(str(project_root))
        path = os.path.normpath(os.path.join(root, rel))
        if not path.startswith(root + os.sep):
            return None
        if (project_root / rel).exists():
            return '/' + rel.lstrip('/')
    except Exception:
        return None
    return None

def _pick_best_width_url(urls, min_width):
    """从已存在候选 URL 里挑选正文展示用的地址。

    min_width <= 0 时保持原顺序首选；min_width > 0 时优先返回首个像素宽 >= min_width
    的档位，全都不足则返回像素宽最大者（供调用方与原图比较，避免放大发糊）。
    """
    if not urls:
        return None
    if min_width <= 0:
        return urls[0]
    first_ok = None
    widest_url, widest_w = None, -1
    for u in urls:
        dims = get_image_dimensions(u)
        w = dims[0] if dims and dims[0] else 0
        if w >= min_width and first_ok is None:
            first_ok = u
        if w > widest_w:
            widest_url, widest_w = u, w
    return first_ok or widest_url or urls[0]


def _pick_existing_optimized(row, project_root, preferred, min_width=0):
    """按 preferred -> large -> feed -> medium -> thumbnail 返回优化图 URL（支持最小宽度偏好）。"""
    if row is None:
        return None
    try:
        keys = row.keys()
    except AttributeError:
        return None

    order = []
    for size in (preferred,) + OPTIMIZED_SIZE_FALLBACK:
        if size and size not in order:
            order.append(size)

    urls = []
    for size in order:
        if min_width > 0 and size == 'thumbnail':
            continue
        col = f'{size}_path'
        if col in keys:
            url = _optimized_abs_to_url(row[col], project_root)
            if url and url not in urls:
                urls.append(url)
    return _pick_best_width_url(urls, min_width)

def get_optimized_image_url(original_url, size='medium', min_width=0):
    """
    将原图URL转换为优化后的URL

    Args:
        original_url: 原图URL，例如 /static/uploads/images/xxx.jpg 或 /static/uploads/optimized/xxx_medium.webp
        size: 尺寸类型 'thumbnail' | 'medium' | 'large' | 'feed'

    Returns:
        优化后的URL，如果不存在则返回原图URL
    """
    try:
        # 验证size参数（防止SQL注入）
        valid_sizes = ['thumbnail', 'medium', 'large', 'feed']
        if size not in valid_sizes:
            logger.warning(f"Invalid size parameter: {size}, using 'medium'")
            size = 'medium'
        resolved_size = size

        # 项目根目录：用 config.BASE_DIR，避免依赖 __file__ 的层级（拆包后易错）
        project_root = BASE_DIR

        # 处理optimized路径的图片（例如 xxx_medium.webp -> 请求尺寸）
        if '/uploads/optimized/' in original_url:
            match = OPTIMIZED_URL_RE.search(original_url)
            if match:
                image_hash = match.group(1)
                # 依次尝试请求尺寸及其回退尺寸，返回第一个真实存在的文件
                candidates = []
                for cand in (resolved_size,) + OPTIMIZED_SIZE_FALLBACK:
                    if min_width > 0 and cand == 'thumbnail':
                        continue
                    new_url = f"/static/uploads/optimized/{image_hash}_{cand}.webp"
                    if (project_root / new_url.lstrip('/')).exists() and new_url not in candidates:
                        candidates.append(new_url)
                picked = _pick_best_width_url(candidates, min_width)
                if picked:
                    logger.debug(f"Converted optimized image {original_url} -> {picked}")
                    return picked
            return original_url

        # 处理原始图片路径
        if '/uploads/images/' not in original_url:
            return original_url

        # 从URL构建完整文件路径
        # /static/uploads/images/xxx.jpg -> /path/to/project/static/uploads/images/xxx.jpg
        full_path = project_root / original_url.lstrip('/')
        # 库里统一存相对 BASE_DIR 的路径；同时兼容未迁移的历史绝对路径
        storage_rel = to_storage_path(full_path)

        # 查询数据库获取优化后的图片路径（SELECT * 兼容没有 feed_path 列的旧库）
        with get_db_context() as conn:
            cursor = conn.cursor()

            cursor.execute('''
                SELECT *
                FROM optimized_images
                WHERE (original_path = ? OR original_path = ? OR original_path LIKE ?)
                AND status = 'completed'
                ORDER BY id DESC
                LIMIT 1
            ''', (storage_rel, str(full_path), '%/' + storage_rel))

            result = cursor.fetchone()

        optimized_url = _pick_existing_optimized(result, project_root, resolved_size, min_width=min_width)
        if optimized_url:
            # 正文场景（min_width>0）：若命中的历史优化图过窄（如早期 185px 宽的竖图 medium），
            # 而磁盘上的原图存在且像素更宽，直接回退原图以保证铺满屏幕后清晰不发糊。
            if min_width > 0:
                dims = get_image_dimensions(optimized_url)
                cur_w = dims[0] if dims and dims[0] else 0
                if cur_w < min_width:
                    orig_dims = get_image_dimensions(original_url)
                    orig_w = orig_dims[0] if orig_dims and orig_dims[0] else 0
                    orig_abs = project_root / original_url.split('?', 1)[0].lstrip('/')
                    if orig_w > cur_w and orig_abs.exists():
                        return original_url
            logger.debug(f"Converted {original_url} -> {optimized_url}")
            return optimized_url

        # 没有任何可用优化图，回退原图
        logger.debug(f"No optimized version found for {original_url}")
        return original_url

    except Exception as e:
        logger.warning(f"Error converting image URL: {e}")
        return original_url

def get_optimized_image_url_cached(original_url, size='medium', min_width=0):
    """
    带缓存的图片URL优化函数

    Args:
        original_url: 原图URL
        size: 优化尺寸（thumbnail/medium/large/feed）
        min_width: 正文最小期望宽度（0 表示列表场景）

    Returns:
        优化后的图片URL
    """
    if not has_app_context() or not hasattr(current_app, 'cache'):
        return get_optimized_image_url(original_url, size, min_width=min_width)

    cache = current_app.cache
    cache_key = f"optimized_image_url_{original_url}_{size}_{min_width}"

    cached_result = cache.get(cache_key)
    if cached_result is not None:
        return cached_result

    result = get_optimized_image_url(original_url, size, min_width=min_width)

    # 已命中优化图可缓存较久；仍回退原图的负结果只缓存很短时间，
    # 避免异步优化任务刚完成时页面长时间仍展示原图。
    timeout = 3600 if result != original_url else 60
    cache.set(cache_key, result, timeout=timeout)
    return result

def extract_post_image_urls(content, limit=9, use_optimized=True, size='medium'):
    """
    提取文章内容中的图片URL

    Args:
        content: 文章内容（HTML）
        limit: 最多提取多少张图片
        use_optimized: 是否使用优化后的图片
        size: 当use_optimized=True时，指定使用哪个尺寸 (thumbnail/medium/large/feed)

    Returns:
        图片URL列表
    """
    content_str = str(content or '')
    image_urls = IMAGE_SRC_PATTERN.findall(content_str)[:limit]

    if use_optimized:
        # 将原图URL转换为优化后的URL（使用缓存）
        image_urls = [get_optimized_image_url_cached(url, size) for url in image_urls]

    return image_urls

def extract_post_excerpt(content, limit=160, content_format='html'):
    from backend.utils.text import make_excerpt
    return make_excerpt(content, limit, content_format=content_format)

def attach_post_excerpts(posts, limit=160):
    """在查看者脱敏后为列表文章附上统一纯文本摘要（原地更新 dict 列表）。"""
    for post in posts or []:
        if isinstance(post, dict):
            post['excerpt'] = extract_post_excerpt(
                post.get('content'), limit=limit,
                content_format=post.get('content_format'),
            )
    return posts

def _srcset_candidate(url):
    """返回 (url, 真实像素宽度)；读不到尺寸时返回 None。

    宽度描述必须写图片文件的真实宽度，不能写各档位的名义上限：
    竖图缩略后 medium 往往只有 185px 宽，若仍标成 ``600w``，浏览器会把
    它当成 3.2x 的高清图，按 ``sizes`` 反推出极小的显示宽度（整张图缩成
    一小块）。
    """
    dims = get_image_dimensions(url)
    if not dims or not dims[0]:
        return None
    return (url, dims[0])

def _dedupe_srcset_candidates(candidates):
    """按真实宽度去重并升序排列，避免同一宽度重复出现。"""
    by_width = {}
    for url, width in candidates:
        by_width.setdefault(width, url)
    return [(by_width[width], width) for width in sorted(by_width)]

def _row_optimized_sizes(row, project_root):
    """把一次查询结果转成 [(url, 真实宽度)]，顺序 medium -> large -> feed。"""
    sizes = []
    if row is None:
        return sizes
    try:
        keys = row.keys()
    except AttributeError:
        return sizes
    for size in OPTIMIZED_SRCSET_SIZES:
        col = f'{size}_path'
        if col in keys:
            url = _optimized_abs_to_url(row[col], project_root)
            if url:
                candidate = _srcset_candidate(url)
                if candidate:
                    sizes.append(candidate)
    return _dedupe_srcset_candidates(sizes)

def _cached_url_helper(cache_key, factory, ttl=3600, negative_ttl=60):
    """在应用上下文里缓存「按 URL 算一次」的小结果。

    负结果（没有 srcset / 没有 HDR 母版 / 不是全景）只缓存很短时间：
    图片刚上传时优化任务是异步的，缓存一小时会让新图长时间拿不到属性。
    """
    if has_app_context() and hasattr(current_app, 'cache'):
        cached = current_app.cache.get(cache_key)
        if cached is not None:
            return cached
        value = factory()
        current_app.cache.set(cache_key, value, timeout=ttl if value else negative_ttl)
        return value
    return factory()

def get_optimized_srcset(original_url):
    """为正文图片生成 srcset（带宽度描述），让浏览器按屏幕和像素密度挑合适尺寸。

    没有两张以上可用尺寸时返回空串——单尺寸 srcset 没有意义，还会让浏览器
    误判而下载更大的图。
    """
    def build():
        try:
            project_root = BASE_DIR
            candidates = []
            match = OPTIMIZED_URL_RE.search(original_url)
            if match:
                image_hash = match.group(1)
                for size in OPTIMIZED_SRCSET_SIZES:
                    url = f'/static/uploads/optimized/{image_hash}_{size}.webp'
                    if (project_root / url.lstrip('/')).exists():
                        candidate = _srcset_candidate(url)
                        if candidate:
                            candidates.append(candidate)
            elif '/uploads/images/' in original_url:
                full_path = project_root / original_url.split('?', 1)[0].lstrip('/')
                storage_rel = to_storage_path(full_path)
                with get_db_context() as conn:
                    row = conn.execute(
                        '''
                        SELECT *
                        FROM optimized_images
                        WHERE (original_path = ? OR original_path = ? OR original_path LIKE ?)
                          AND status = 'completed'
                        ORDER BY id DESC
                        LIMIT 1
                        ''',
                        (storage_rel, str(full_path), '%/' + storage_rel),
                    ).fetchone()
                candidates = _row_optimized_sizes(row, project_root)

            candidates = _dedupe_srcset_candidates(candidates)
            if len(candidates) < 2:
                return ''
            return ', '.join(f'{url} {width}w' for url, width in candidates)
        except Exception as exc:
            logger.debug('Failed to build srcset for %s: %s', original_url, exc)
            return ''

    return _cached_url_helper(f'srcset_{original_url}', build)

def get_hdr_source_url(original_url):
    """找出原图对应的 HDR 母版，返回 ``(url, mime)``；没有则返回 None。"""
    def build():
        try:
            if '/uploads/images/' not in original_url:
                return None
            path = BASE_DIR / original_url.split('?', 1)[0].lstrip('/')
            master = hdr_master_path_for(path)
            if master is None:
                return None
            mime = hdr_mime_type(master.suffix)
            if not mime:
                return None
            return (f'/static/uploads/images/{master.name}', mime)
        except Exception as exc:
            logger.debug('Failed to resolve HDR master for %s: %s', original_url, exc)
            return None

    return _cached_url_helper(f'hdr_{original_url}', build)

def get_image_dimensions(image_url):
    """读取本地图片的像素尺寸（缓存），失败返回 None。"""
    def build():
        try:
            if not image_url.startswith('/static/'):
                return None
            path = BASE_DIR / image_url.split('?', 1)[0].lstrip('/')
            if not path.exists():
                return None
            from PIL import Image
            with Image.open(path) as img:
                return (img.width, img.height)
        except Exception:
            return None

    return _cached_url_helper(f'dims_{image_url}', build)

def is_panorama_image(image_url):
    """按宽高比判断是否全景图，决定是否加 Safari 的 ``controls`` 查看器。"""
    dims = get_image_dimensions(image_url)
    if not dims:
        return False
    width, height = dims
    return width >= PANORAMA_MIN_WIDTH and height > 0 and \
        (width / height) >= PANORAMA_MIN_RATIO

def _upgrade_img_tag(tag):
    """给单张正文图片补上 srcset / sizes / HDR 源 / 全景 controls。"""
    src_match = IMG_SRC_ATTR_PATTERN.search(tag)
    if not src_match:
        return tag

    src = src_match.group(1)
    attrs = []
    dims = get_image_dimensions(src)

    srcset = get_optimized_srcset(src)
    if srcset and ' srcset=' not in tag.lower():
        attrs.append(f'srcset="{srcset}"')
        # sizes 只描述图片在页面中的「布局显示宽度」（对应正文容器宽度），
        # 不能拿 srcset 候选的最大像素宽 cap_width 去钳制——竖图候选若只有 185w/270w，
        # sizes 会被锁成 164~270px，图片在手机上也只显示四成宽。
        # 源文件实际像素宽由 srcset 的 w 描述符匹配（高分屏挑清晰大图），与布局宽度解耦。
        sizes = '(min-width: 1400px) 760px, (min-width: 769px) 680px, calc(100vw - 40px)'
        attrs.append(f'sizes="{sizes}"')

    # 补上宽高属性，加载前就能占位，避免图片撑开导致布局跳动
    if dims and ' width=' not in tag.lower():
        attrs.append(f'width="{dims[0]}"')
        attrs.append(f'height="{dims[1]}"')

    if ' decoding=' not in tag.lower():
        attrs.append('decoding="async"')

    if is_panorama_image(src):
        attrs.append('controls')

    body = tag.rstrip()
    if body.endswith('/>'):
        new_tag = f'{body[:-2]}{"".join(" " + a for a in attrs)}>'
    elif body.endswith('>'):
        new_tag = f'{body[:-1]}{"".join(" " + a for a in attrs)}>'
    else:
        return tag

    hdr = get_hdr_source_url(src)
    if hdr:
        hdr_url, hdr_mime = hdr
        # 支持的浏览器（Safari 27）走 HDR 母版，其它浏览器继续用优化后的 WebP
        new_tag = (
            f'<picture class="post-media-picture">'
            f'<source srcset="{hdr_url}" type="{hdr_mime}">'
            f'{new_tag}</picture>'
        )
    return new_tag

def rewrite_post_image_sources(content_html, size='medium'):
    """在服务端统一处理正文图片结构，避免模板和前端再做补救。"""
    html = str(content_html or '')

    def replace_src(match):
        prefix, original_url, suffix = match.groups()
        # 正文配图最小期望宽 600px：避开历史遗留的窄 medium 缩略图，优先清晰源图；
        # 走缓存避免每次详情页访问都为每张图重复查库校验文件。
        optimized_url = get_optimized_image_url_cached(original_url, size, min_width=600)
        return f'{prefix}{optimized_url}{suffix}'

    html = IMG_TAG_SRC_REWRITE_PATTERN.sub(replace_src, html)
    html = IMG_LOADING_ATTR_PATTERN.sub(r'<img loading="lazy"\1>', html)
    html = MEDIA_PARAGRAPH_PATTERN.sub(r'<p class="post-media-block">\1</p>', html)
    # 图片结构与响应式属性放在最后一步：先按 <img> 包段落，再升级成 <picture>
    html = IMG_TAG_PATTERN.sub(lambda m: _upgrade_img_tag(m.group(0)), html)
    return html

def determine_mobile_image_layout(image_count):
    if image_count <= 1:
        return 'single'
    if image_count <= 4:
        return 'grid-4'
    if image_count <= 6:
        return 'grid-6'
    return 'grid-9'

def build_post_card_payload(post):
    post_dict = serialize_post_for_json(post)
    # 首页/分类信息流优先使用较大的优化图，避免桌面端卡片放大后发糊
    image_urls = extract_post_image_urls(post_dict.get('content'), size='large')
    post_dict['image_urls'] = image_urls
    post_dict['image_count'] = len(image_urls)
    post_dict['mobile_image_layout'] = determine_mobile_image_layout(len(image_urls))
    post_dict['excerpt'] = extract_post_excerpt(
        post_dict.get('content'),
        limit=160,
        content_format=post_dict.get('content_format'),
    )
    return post_dict

def build_post_card_payloads(posts):
    return [build_post_card_payload(post) for post in posts]

def serialize_post_for_json(post):
    """Serialize post rows for lightweight JSON responses."""
    post_dict = dict(post) if hasattr(post, 'keys') else {}
    if not post_dict and hasattr(post, '_asdict'):
        post_dict = post._asdict()
    if not post_dict:
        post_dict = {
            'id': getattr(post, 'id', None),
            'title': getattr(post, 'title', ''),
            'content': getattr(post, 'content', ''),
            'category_name': getattr(post, 'category_name', None),
            'created_at': getattr(post, 'created_at', None),
            'is_published': getattr(post, 'is_published', True),
            'access_level': getattr(post, 'access_level', 'public')
        }

    created_at = post_dict.get('created_at')
    if created_at and hasattr(created_at, 'isoformat'):
        post_dict['created_at'] = created_at.isoformat()

    # 绝不向客户端暴露文章访问密码
    post_dict.pop('access_password', None)

    return post_dict
