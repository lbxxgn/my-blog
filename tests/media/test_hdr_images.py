"""HDR 照片（gain map）保留与正文 <picture> 渲染的测试。"""

import io

import pytest
from PIL import Image
from werkzeug.datastructures import FileStorage

from backend.utils import hdr as hdr_utils
from backend.utils.image_upload import prepare_image_upload, store_image_upload
from backend.services import post_media as post_media


HEIC_GAIN_MAP_MARKER = b'urn:com:apple:photo:2020:aux:hdrgainmap'


def _heic_bytes(size=(2400, 900), marker=HEIC_GAIN_MAP_MARKER):
    """生成一张（可标记为 HDR 的）HEIC，用作上传测试素材。"""
    pytest.importorskip('pillow_heif')
    from pillow_heif import register_heif_opener

    register_heif_opener()
    img = Image.new('RGB', size, (210, 40, 60))
    buffer = io.BytesIO()
    img.save(buffer, format='HEIF', quality=80)
    data = buffer.getvalue()
    return data + marker if marker else data


class TestHdrDetection:
    def test_detects_marker_in_bytes(self):
        assert hdr_utils.has_hdr_gain_map(b'junk' + HEIC_GAIN_MAP_MARKER + b'junk')
        assert hdr_utils.has_hdr_gain_map(b'xmp: hdrgm:Version="1.0"')
        assert hdr_utils.has_hdr_gain_map(b'urn:iso:std:iso:ts:21496:-1')

    def test_ignores_plain_jpeg(self):
        buffer = io.BytesIO()
        Image.new('RGB', (32, 32), (1, 2, 3)).save(buffer, format='JPEG')
        assert hdr_utils.has_hdr_gain_map(buffer.getvalue()) is False

    def test_detects_marker_in_file(self, tmp_path):
        target = tmp_path / 'photo.jpg'
        target.write_bytes(b'\xff\xd8' + b'ns.adobe.com/hdr-gain-map' + b'\xff\xd9')
        assert hdr_utils.has_hdr_gain_map(target) is True
        assert hdr_utils.has_hdr_gain_map(tmp_path / 'missing.jpg') is False

    def test_master_path_convention(self, tmp_path):
        primary = tmp_path / '20260101-120000-ab12cd34.jpg'
        primary.write_bytes(b'jpeg')
        assert hdr_utils.hdr_master_path_for(primary) is None

        master = tmp_path / '20260101-120000-ab12cd34-hdr.heic'
        master.write_bytes(b'heic')
        assert hdr_utils.hdr_master_path_for(primary) == master
        assert hdr_utils.hdr_mime_type('.heic') == 'image/heic'
        assert hdr_utils.hdr_mime_type('.gif') is None


class TestHdrUpload:
    def test_heic_with_gain_map_keeps_hdr_master(self, tmp_path):
        data = _heic_bytes()
        upload = FileStorage(stream=io.BytesIO(data), filename='IMG_0001.heic')

        prepared = prepare_image_upload(upload)

        # 兼容版仍是 JPEG，HDR 母版保留原始 HEIC/HEIF 字节
        assert prepared.file_type == 'jpg'
        assert prepared.hdr_type in ('heic', 'heif')
        assert prepared.hdr_content == data

    def test_heic_without_gain_map_has_no_master(self, tmp_path):
        data = _heic_bytes(marker=b'')
        upload = FileStorage(stream=io.BytesIO(data), filename='IMG_0002.heic')

        prepared = prepare_image_upload(upload)

        assert prepared.file_type == 'jpg'
        assert prepared.hdr_content is None

    def test_store_upload_writes_master_beside_primary(self, tmp_path):
        data = _heic_bytes()
        upload = FileStorage(stream=io.BytesIO(data), filename='IMG_0003.heic')

        stored = store_image_upload(upload, images_dir=tmp_path)

        assert stored.path.exists()
        assert stored.path.suffix == '.jpg'
        masters = list(tmp_path.glob(f'{stored.path.stem}-hdr.*'))
        assert len(masters) == 1
        assert masters[0].read_bytes() == data
        with Image.open(stored.path) as img:
            assert img.format == 'JPEG'


class TestPostImageMarkup:
    def test_adds_srcset_and_sizes(self, monkeypatch):
        monkeypatch.setattr(post_media, 'get_optimized_image_url',
                            lambda url, size='medium', min_width=0: '/static/uploads/optimized/aaa111_large.webp')
        monkeypatch.setattr(
            post_media, 'get_optimized_srcset',
            lambda url: '/static/uploads/optimized/aaa111_medium.webp 600w, '
                        '/static/uploads/optimized/aaa111_large.webp 1200w')
        monkeypatch.setattr(post_media, 'get_hdr_source_url', lambda url: None)
        monkeypatch.setattr(post_media, 'get_image_dimensions', lambda url: (600, 400))

        html = post_media.rewrite_post_image_sources(
            '<p><img src="/static/uploads/images/aaa111.jpg" alt="demo"></p>')

        assert 'srcset="/static/uploads/optimized/aaa111_medium.webp 600w' in html
        assert 'sizes="(min-width: 1400px) 760px, (min-width: 769px) 680px, calc(100vw - 40px)"' in html
        assert 'width="600"' in html and 'height="400"' in html
        assert 'decoding="async"' in html
        assert 'class="post-media-block"' in html

    def test_tall_image_uses_real_widths_for_srcset(self, tmp_path, monkeypatch):
        """竖图缩略后实际宽度远小于档位名义宽度，srcset 必须写真实宽度。"""
        monkeypatch.setattr(post_media, 'BASE_DIR', tmp_path)
        optimized_dir = tmp_path / 'static' / 'uploads' / 'optimized'
        optimized_dir.mkdir(parents=True)
        image_hash = 'abc123de'
        for size, dims in {'medium': (185, 400), 'large': (370, 800), 'feed': (591, 1280)}.items():
            Image.new('RGB', dims, (200, 220, 240)).save(
                optimized_dir / f'{image_hash}_{size}.webp', 'WEBP')

        html = post_media._upgrade_img_tag(
            f'<img src="/static/uploads/optimized/{image_hash}_medium.webp" alt="">')

        assert ' 185w' in html and ' 370w' in html and ' 591w' in html
        assert ' 600w' not in html and ' 1200w' not in html
        # sizes 只描述布局显示宽度，不能被候选最大像素宽 591px 钳制
        assert 'sizes="(min-width: 1400px) 760px, (min-width: 769px) 680px, calc(100vw - 40px)"' in html

    def test_hdr_source_wrapped_in_picture(self, monkeypatch):
        monkeypatch.setattr(post_media, 'get_optimized_image_url',
                            lambda url, size='medium', min_width=0: '/static/uploads/optimized/aaa222_medium.webp')
        monkeypatch.setattr(post_media, 'get_optimized_srcset', lambda url: '')
        monkeypatch.setattr(
            post_media, 'get_hdr_source_url',
            lambda url: ('/static/uploads/images/aaa222-hdr.heic', 'image/heic'))
        monkeypatch.setattr(post_media, 'is_panorama_image', lambda url: False)

        html = post_media.rewrite_post_image_sources(
            '<p><img src="/static/uploads/images/aaa222.jpg" alt="hdr"></p>')

        assert '<picture class="post-media-picture">' in html
        assert '<source srcset="/static/uploads/images/aaa222-hdr.heic" type="image/heic">' in html
        assert '/static/uploads/optimized/aaa222_medium.webp' in html

    def test_panorama_gets_controls(self, monkeypatch):
        monkeypatch.setattr(post_media, 'get_optimized_image_url',
                            lambda url, size='medium', min_width=0: '/static/uploads/optimized/aaa333_medium.webp')
        monkeypatch.setattr(post_media, 'get_optimized_srcset', lambda url: '')
        monkeypatch.setattr(post_media, 'get_hdr_source_url', lambda url: None)
        monkeypatch.setattr(post_media, 'is_panorama_image', lambda url: True)

        html = post_media.rewrite_post_image_sources(
            '<p><img src="/static/uploads/images/aaa333.jpg"></p>')

        assert 'controls' in html

    def test_is_panorama_image_by_ratio(self, tmp_path, monkeypatch):
        monkeypatch.setattr(post_media, 'BASE_DIR', tmp_path)
        images = tmp_path / 'static' / 'uploads' / 'images'
        images.mkdir(parents=True)

        pano = images / 'pano.jpg'
        Image.new('RGB', (2000, 700), (0, 0, 0)).save(pano, format='JPEG')
        normal = images / 'normal.jpg'
        Image.new('RGB', (800, 600), (0, 0, 0)).save(normal, format='JPEG')

        assert post_media.is_panorama_image('/static/uploads/images/pano.jpg') is True
        assert post_media.is_panorama_image('/static/uploads/images/normal.jpg') is False
        assert post_media.is_panorama_image('/static/uploads/images/nope.jpg') is False
