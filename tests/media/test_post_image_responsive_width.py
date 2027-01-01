"""正文配图自适应宽度与清晰度回退单元测试。

背景：
1. 早期 medium 档把竖图压成 185px 宽的历史缩略图留在磁盘与 optimized_images 表中，
   _upgrade_img_tag 把它的像素宽写入 <img width="164">，配 CSS width:auto 让配图只占四成屏幕宽。
2. 只改 CSS 宽度为 100% 后，若仍加载 164px 旧缩略图会放大发糊，因此正文渲染传入
   min_width=600：优先选够宽的原图/高档优化图，而列表缩略图调用保持 min_width=0 原行为。
"""
from PIL import Image
import pytest

from backend.services import post_media


@pytest.fixture()
def media_env(tmp_path, monkeypatch):
    """在临时目录内构造原图 + 164px 旧 medium 图，并 monkeypatch 路径根与 DB 查询。"""
    monkeypatch.setattr(post_media, 'BASE_DIR', tmp_path)
    monkeypatch.setattr(post_media, '_URL_CACHE', {}, raising=False)
    images_dir = tmp_path / 'static' / 'uploads' / 'images'
    opt_dir = tmp_path / 'static' / 'uploads' / 'optimized'
    images_dir.mkdir(parents=True)
    opt_dir.mkdir(parents=True)

    # 清空缓存装饰器缓存（_cached_url_helper 内部 cache 走 app cache / 字典）
    get_dims = post_media.get_image_dimensions
    try:
        get_dims.cache_clear()
    except AttributeError:
        pass

    original_rel = 'static/uploads/images/orig_demo.jpg'
    medium_rel = 'static/uploads/optimized/abc12345_medium.webp'
    Image.new('RGB', (1600, 1000), (200, 100, 50)).save(tmp_path / original_rel, 'JPEG')
    Image.new('RGB', (164, 102), (200, 100, 50)).save(tmp_path / medium_rel, 'WEBP')

    row = {
        'original_path': original_rel,
        'thumbnail_path': medium_rel,
        'medium_path': medium_rel,
        'large_path': None,
        'feed_path': None,
        'status': 'completed',
    }

    class _FakeConn:
        def execute(self, *args, **kwargs):
            outer = self

            class _Cur:
                def fetchone(self):
                    return row

            return _Cur()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    # 直接替换 get_db_context 上下文管理器
    from contextlib import contextmanager

    @contextmanager
    def fake_ctx():
        yield _FakeConn()

    monkeypatch.setattr(post_media, 'get_db_context', fake_ctx)
    # 关闭进程内 URL 结果缓存干扰：每次 monkeypatch get_optimized_image_url_cached 不需要，
    # 直接调用 get_optimized_image_url / rewrite_post_image_sources 走 _cached_url_helper
    # 若其内部 cache 非空，通过 fixture 隔离返回包装
    return {
        'tmp_path': tmp_path,
        'original_url': '/static/uploads/images/orig_demo.jpg',
        'medium_url': '/static/uploads/optimized/abc12345_medium.webp',
        'opt_dir': opt_dir,
    }


def test_body_image_rewrites_narrow_legacy_medium_to_original(media_env):
    """正文配图：只有 164px 旧 medium 时自动回退 1600px 原图，width 属性也为原图宽。"""
    # 直接用未被缓存包装的底层函数验证尺寸选择
    url = post_media.get_optimized_image_url.__wrapped__(
        media_env['original_url'], 'medium', min_width=600
    ) if hasattr(post_media.get_optimized_image_url, '__wrapped__') else None
    if url is None:
        url = post_media.get_optimized_image_url(media_env['original_url'], 'medium', min_width=600)
    assert url == media_env['original_url']

    # 列表/卡片默认调用（min_width=0）仍返回 medium，不增加列表大图加载负担
    default_url = post_media._pick_existing_optimized(
        {
            'thumbnail_path': media_env['medium_url'],
            'medium_path': media_env['medium_url'],
            'large_path': None,
            'feed_path': None,
        },
        media_env['tmp_path'],
        'medium',
    )
    assert default_url == media_env['medium_url']


def test_body_image_prefers_wide_large_over_original(media_env):
    """若存在宽度达标的 large 优化档（1280px），优先用压缩后的 large 而非原始大图。"""
    large_rel = 'static/uploads/optimized/abc12345_large.webp'
    Image.new('RGB', (1280, 800), (10, 20, 30)).save(media_env['tmp_path'] / large_rel, 'WEBP')
    row = {
        'medium_path': media_env['medium_url'],
        'large_path': large_rel,
        'feed_path': None,
    }
    picked = post_media._pick_existing_optimized(
        row, media_env['tmp_path'], 'medium', min_width=600
    )
    assert picked.endswith('_large.webp')


def test_optimized_url_branch_also_skips_narrow_medium(media_env):
    """已保存过一次的 <img src="_medium.webp"> 再次渲染时，同样跳过 164px 旧图选 1280px large。"""
    large_rel = 'static/uploads/optimized/abc12345_large.webp'
    Image.new('RGB', (1280, 800), (10, 20, 30)).save(media_env['tmp_path'] / large_rel, 'WEBP')
    large_url = '/static/uploads/optimized/abc12345_large.webp'
    picked = post_media._pick_best_width_url(
        [media_env['medium_url'], large_url], min_width=600
    )
    assert picked == large_url

def test_upgrade_img_tag_sizes_never_clamped_by_narrow_candidates(monkeypatch):
    """即便 srcset 最大候选只有 185w，sizes 也只写布局宽度，不写 cap_width 上限。"""
    monkeypatch.setattr(post_media, 'get_optimized_image_url', lambda u, s='medium', min_width=0: '/static/uploads/optimized/x_medium.webp')
    monkeypatch.setattr(
        post_media, 'get_optimized_srcset',
        lambda u: '/static/uploads/optimized/x_medium.webp 185w, /static/uploads/optimized/x_large.webp 270w',
    )
    monkeypatch.setattr(post_media, 'get_hdr_source_url', lambda u: None)
    monkeypatch.setattr(post_media, 'get_image_dimensions', lambda u: (185, 246))
    monkeypatch.setattr(post_media, 'is_panorama_image', lambda u: False)

    html = post_media._upgrade_img_tag('<img src="/static/uploads/optimized/x_medium.webp">')
    assert 'srcset=' in html and '185w' in html and '270w' in html
    assert '270px' not in html and '185px' not in html.split('srcset=')[1]  # sizes 内不含像素钳制
    assert 'calc(100vw - 40px)' in html
