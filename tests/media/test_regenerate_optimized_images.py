"""重新生成优化图脚本测试：跟踪 feed 档、竖图按宽度分档修复与幂等判定。"""
import importlib.util
import sqlite3
from pathlib import Path

from PIL import Image
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def regen_module():
    spec = importlib.util.spec_from_file_location(
        'regenerate_optimized_images', PROJECT_ROOT / 'scripts' / 'regenerate_optimized_images.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_tracked_sizes_include_feed(regen_module):
    assert set(regen_module.TRACKED_SIZES) == {'thumbnail', 'medium', 'large', 'feed'}


def test_regenerate_fixes_portrait_sizes_and_updates_feed_path(tmp_path, temp_db, monkeypatch, regen_module):
    img_path = tmp_path / 'tall_source.png'
    Image.new('RGB', (1170, 2532), (200, 220, 240)).save(img_path, 'PNG')
    out_dir = tmp_path / 'optimized'
    monkeypatch.setattr(regen_module, 'OUTPUT_DIR', out_dir)

    # 造一条旧记录：medium/large 指向不存在的旧文件（旧规则产物），feed_path 为空
    conn = sqlite3.connect(temp_db)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute(
            "INSERT INTO optimized_images (original_path, original_hash, thumbnail_path, medium_path, large_path, feed_path, status) "
            "VALUES (?, 'tallhash', 'old_t_thumb.webp', 'old_t_medium.webp', 'old_t_large.webp', NULL, 'completed')",
            (str(img_path),),
        )
        conn.commit()
        row = dict(conn.execute(
            'SELECT * FROM optimized_images WHERE original_hash = ?', ('tallhash',)).fetchone())
    finally:
        conn.close()

    original = regen_module.resolve_original(row['original_path'])
    assert original == img_path
    expected = regen_module.expected_dimensions(img_path)
    assert regen_module.is_outdated(row, expected) is True

    assert regen_module.regenerate(row, img_path) is True

    conn = sqlite3.connect(temp_db)
    conn.row_factory = sqlite3.Row
    try:
        new_row = dict(conn.execute('SELECT * FROM optimized_images WHERE id = ?', (row['id'],)).fetchone())
    finally:
        conn.close()

    # 4 档均已写入且文件存在
    for size in ('thumbnail', 'medium', 'large', 'feed'):
        p = new_row[f'{size}_path']
        assert p and Path(p).is_file(), (size, p)

    with Image.open(new_row['medium_path']) as medium:
        assert medium.size == (720, 1558)
    with Image.open(new_row['thumbnail_path']) as thumb:
        assert thumb.size == (139, 300)
    with Image.open(new_row['large_path']) as large_img:
        assert large_img.width == 1170  # 原图仅 1170 宽，不放大
    with Image.open(new_row['feed_path']) as feed_img:
        assert feed_img.width == 1170

    # 统计包含 4 档总大小
    expected_total = sum(Path(new_row[f'{s}_path']).stat().st_size for s in ('thumbnail', 'medium', 'large', 'feed'))
    assert new_row['optimized_size'] == expected_total
    assert new_row['original_size'] == img_path.stat().st_size

    # 更新后不再判定为过时（幂等）
    assert regen_module.is_outdated(new_row, expected) is False


def test_is_outdated_flags_missing_feed_only(tmp_path, regen_module):
    """三档尺寸都对、仅缺 feed 的历史记录也必须判定为需更新。"""
    img_path = tmp_path / 'src.png'
    Image.new('RGB', (3000, 2000), (1, 2, 3)).save(img_path, 'PNG')
    expected = regen_module.expected_dimensions(img_path)

    files = {}
    for size in ('thumbnail', 'medium', 'large'):
        p = tmp_path / f'ok_{size}.webp'
        Image.new('RGB', expected[size], (1, 2, 3)).save(p, 'WEBP')
        files[f'{size}_path'] = str(p)
    row = {
        'thumbnail_path': files['thumbnail_path'],
        'medium_path': files['medium_path'],
        'large_path': files['large_path'],
        'feed_path': None,
    }
    assert regen_module.is_outdated(row, expected) is True

    # 补上 feed 后即不再过时
    feed_file = tmp_path / 'ok_feed.webp'
    Image.new('RGB', expected['feed'], (1, 2, 3)).save(feed_file, 'WEBP')
    row['feed_path'] = str(feed_file)
    assert regen_module.is_outdated(row, expected) is False
