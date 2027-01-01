"""图片优化残留清理测试：旧产物/孤儿文件、失效记录、HDR 母版保护与旧尺寸检测。"""
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from PIL import Image
import pytest

from backend.services.image_residue_cleanup import (
    cleanup_image_residue,
    find_image_residue,
)
from backend.utils.image_cleanup import find_orphan_uploads

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def upload_env(tmp_path, temp_db, monkeypatch):
    """临时项目根 + uploads 目录，DB 存与生产一致的相对路径 static/uploads/...。"""
    monkeypatch.setattr('backend.utils.media_paths.BASE_DIR', tmp_path)
    # 复制一份原图目录结构
    root = tmp_path / 'static' / 'uploads'
    images = root / 'images'
    optimized = root / 'optimized'
    images.mkdir(parents=True)
    optimized.mkdir(parents=True)
    monkeypatch.setattr('backend.config.UPLOAD_FOLDER', str(root))
    return {
        'tmp': tmp_path,
        'root': root,
        'images': images,
        'optimized': optimized,
        'db_path': temp_db,
    }


def _write_bytes(path: Path, data=b'x'):
    path.write_bytes(data)
    return path


def _insert_record(db_path, **cols):
    conn = sqlite3.connect(db_path)
    try:
        keys = ', '.join(cols.keys())
        marks = ', '.join('?' for _ in cols)
        conn.execute(f'INSERT INTO optimized_images ({keys}) VALUES ({marks})', tuple(cols.values()))
        conn.commit()
    finally:
        conn.close()


def _insert_post(db_path, content):
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO posts (title, content, is_published, post_type, type, content_format) "
            "VALUES ('残留测试', ?, 1, 'blog', 'post', 'html')",
            (content,),
        )
        conn.commit()
    finally:
        conn.close()


def test_find_orphan_uploads_protects_hdr_master(upload_env):
    """HDR 母版数据库里不出现文件名，但主文件仍被引用时绝不能当孤儿删。"""
    _insert_post(upload_env['db_path'], '<p><img src="/static/uploads/images/pic.jpg"></p>')
    _write_bytes(upload_env['images'] / 'pic.jpg', b'jpg')
    _write_bytes(upload_env['images'] / 'pic-hdr.heic', b'hdr')
    _write_bytes(upload_env['images'] / 'orphan.jpg', b'jpg')
    _write_bytes(upload_env['images'] / 'orphan-hdr.heic', b'hdr')

    report = find_orphan_uploads(upload_folder=str(upload_env['root']))
    orphan_names = {Path(item['path']).name for item in report['orphans']}
    assert 'pic.jpg' not in orphan_names
    assert 'pic-hdr.heic' not in orphan_names
    assert {'orphan.jpg', 'orphan-hdr.heic'} <= orphan_names


def test_residue_classification_dry_run_and_apply(upload_env):
    images, optimized, root = upload_env['images'], upload_env['optimized'], upload_env['root']
    db_path = upload_env['db_path']

    # 有效记录（原图存在）
    _write_bytes(images / 'used.jpg', b'used-original')
    _write_bytes(images / 'used-hdr.heic', b'hdr')
    for size in ('thumbnail', 'medium', 'large', 'feed'):
        _write_bytes(optimized / f'used_{size}.webp', b'used-' + size.encode())
    _insert_record(
        db_path,
        original_path='static/uploads/images/used.jpg',
        original_hash='used',
        thumbnail_path='static/uploads/optimized/used_thumbnail.webp',
        medium_path='static/uploads/optimized/used_medium.webp',
        large_path='static/uploads/optimized/used_large.webp',
        feed_path='static/uploads/optimized/used_feed.webp',
        status='completed',
    )

    # 旧单文件方案产物（无引用）
    _write_bytes(images / 'old_optimized.webp', b'legacy1')
    _write_bytes(images / 'old_thumb.webp', b'legacy2')
    # 旧产物但正文仍在引用 → 必须保留
    _write_bytes(images / 'ref_thumb.webp', b'keep-legacy')
    _insert_post(db_path, '<p><img src="/static/uploads/images/ref_thumb.webp"></p>')

    # optimized/ 孤儿文件与中断残留 .tmp
    _write_bytes(optimized / 'ghost_medium.webp', b'ghost')
    _write_bytes(optimized / 'crash_large.webp.123.tmp', b'tmp')

    # 失效记录 B：原图丢失，独占优化文件
    _write_bytes(optimized / 'missing_medium.webp', b'mm')
    _write_bytes(optimized / 'missing_large.webp', b'ml')
    _insert_record(
        db_path,
        original_path='static/uploads/images/missing.jpg',
        original_hash='missing',
        medium_path='static/uploads/optimized/missing_medium.webp',
        large_path='static/uploads/optimized/missing_large.webp',
        status='completed',
    )
    # 失效记录 C：原图丢失，但优化文件仍被正文直接引用 → 只删记录保留文件
    _write_bytes(optimized / 'kept_medium.webp', b'kept')
    _insert_post(db_path, '<p><img src="/static/uploads/optimized/kept_medium.webp"></p>')
    _insert_record(
        db_path,
        original_path='static/uploads/images/missing2.jpg',
        original_hash='missing2',
        medium_path='static/uploads/optimized/kept_medium.webp',
        status='completed',
    )

    # --- 扫描分类 ---
    report = find_image_residue(upload_folder=str(root))
    summary = report['summary']
    assert summary['legacy_count'] == 2
    assert summary['skipped_referenced_legacy'] == 1
    assert {f['name'] for f in report['legacy_files']} == {'old_optimized.webp', 'old_thumb.webp'}
    assert summary['orphan_optimized_count'] == 2
    assert {f['name'] for f in report['orphan_optimized']} == {'ghost_medium.webp', 'crash_large.webp.123.tmp'}
    assert summary['dangling_record_count'] == 2
    assert summary['dangling_file_count'] == 3
    kept_flagged = [
        f for r in report['dangling_records'] for f in r['files'] if f['referenced_by_business']
    ]
    assert [f['name'] for f in kept_flagged] == ['kept_medium.webp']

    # --- dry-run 不改动任何东西 ---
    dry = cleanup_image_residue(dry_run=True, upload_folder=str(root))
    assert dry['dry_run'] is True
    assert dry['deleted_count'] == 0 and dry['deleted_records'] == 0
    assert {f['name'] for f in dry['planned_file_deletes']} == {
        'old_optimized.webp', 'old_thumb.webp', 'ghost_medium.webp', 'crash_large.webp.123.tmp',
    }
    for name in ('old_optimized.webp', 'old_thumb.webp', 'ghost_medium.webp', 'missing_medium.webp'):
        assert (root / ('optimized' if name.startswith(('ghost', 'missing')) else 'images') / name).exists()

    # --- apply：只删旧产物与孤儿，失效记录默认保留 ---
    applied = cleanup_image_residue(dry_run=False, upload_folder=str(root))
    assert applied['deleted_count'] == 4
    assert not (images / 'old_optimized.webp').exists()
    assert not (images / 'old_thumb.webp').exists()
    assert not (optimized / 'ghost_medium.webp').exists()
    assert not (optimized / 'crash_large.webp.123.tmp').exists()
    assert (images / 'ref_thumb.webp').exists()
    assert (images / 'used.jpg').exists() and (images / 'used-hdr.heic').exists()
    assert (optimized / 'used_feed.webp').exists()
    assert (optimized / 'missing_medium.webp').exists()
    assert applied['deleted_records'] == 0

    # --- opt-in 清理失效记录：删记录 + 独占文件，保留业务引用文件，并在删前生成备份 ---
    pruned = cleanup_image_residue(
        dry_run=False, prune_dangling_records=True,
        upload_folder=str(root), backup_dir=upload_env['tmp'] / 'bk',
    )
    assert pruned['deleted_records'] == 2
    assert not (optimized / 'missing_medium.webp').exists()
    assert not (optimized / 'missing_large.webp').exists()
    assert (optimized / 'kept_medium.webp').exists()
    assert [f['name'] for f in pruned['kept_business_referenced_files']] == ['kept_medium.webp']

    backup_file = Path(pruned['backup_file'])
    assert backup_file.is_file()
    bk_conn = sqlite3.connect(str(backup_file))
    try:
        # 备份是在删记录之前做的，仍能看到两条失效记录
        cnt = bk_conn.execute('SELECT COUNT(*) FROM optimized_images').fetchone()[0]
        assert cnt == 3
    finally:
        bk_conn.close()

    conn = sqlite3.connect(db_path)
    try:
        remaining = conn.execute('SELECT COUNT(*) FROM optimized_images').fetchone()[0]
        assert remaining == 1  # 仅剩有效记录 used
    finally:
        conn.close()

    # --- 幂等：再跑一次无任何可清理项 ---
    again = cleanup_image_residue(dry_run=True, prune_dangling_records=True, upload_folder=str(root))
    assert again['summary']['pending_cleanup_count'] == 0
    assert again['summary']['dangling_record_count'] == 0
    assert again['planned_record_deletes'] == []


def test_check_stale_detects_old_narrow_thumbnail(upload_env):
    images, optimized, db_path = upload_env['images'], upload_env['optimized'], upload_env['db_path']
    _write_bytes(images / 'tall.jpg', b'orig')
    # 用真实像素尺寸生成一张正确原图与旧版外框规则产物
    Image.new('RGB', (1170, 2532), (10, 20, 30)).save(images / 'tall.jpg', 'JPEG')
    Image.new('RGB', (185, 400), (10, 20, 30)).save(optimized / 'tall_medium.webp', 'WEBP')
    _insert_record(
        db_path,
        original_path='static/uploads/images/tall.jpg',
        medium_path='static/uploads/optimized/tall_medium.webp',
        status='completed',
    )

    report = find_image_residue(upload_folder=str(upload_env['root']), check_stale=True)
    assert report['summary']['stale_count'] == 1
    sample = report['stale_records'][0]
    assert sample['mismatches'] == [{'size': 'medium', 'actual': [185, 400], 'expected': [720, 1558]}]
    # 检测只是提示，不把文件列入清理
    assert report['summary']['pending_cleanup_count'] == 0


def test_cli_subprocess_apply_and_json(tmp_path):
    """真实子进程运行脚本：--json 输出可解析、--apply 真删除、默认 dry-run。"""
    root = tmp_path / 'uploads'
    (root / 'images').mkdir(parents=True)
    (root / 'optimized').mkdir(parents=True)
    _write_bytes(root / 'images' / 'legacy_thumb.webp', b'old')
    _write_bytes(root / 'optimized' / 'orphan_medium.webp', b'orphan')

    db_file = tmp_path / 'cli.db'
    conn = sqlite3.connect(str(db_file))
    conn.executescript('''
        CREATE TABLE posts (id INTEGER PRIMARY KEY, title TEXT, content TEXT);
        CREATE TABLE optimized_images (
            id INTEGER PRIMARY KEY AUTOINCREMENT, original_path TEXT NOT NULL, original_hash TEXT,
            thumbnail_path TEXT, medium_path TEXT, large_path TEXT, feed_path TEXT,
            original_size INTEGER, optimized_size INTEGER, status TEXT DEFAULT 'pending',
            error_message TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            completed_at TIMESTAMP
        );
    ''')
    conn.commit()
    conn.close()

    env = {
        **os.environ,
        'DATABASE_URL': f'sqlite:///{db_file}',
        'SKIP_SECRET_KEY_CHECK': '1',
        'SECRET_KEY': os.environ.get('SECRET_KEY', 'test-secret-key-for-cli-subprocess-1234567890'),
    }
    script = str(PROJECT_ROOT / 'scripts' / 'cleanup_image_residue.py')

    # 默认 dry-run
    r_dry = subprocess.run(
        [sys.executable, script, '--upload-folder', str(root), '--json'],
        cwd=str(PROJECT_ROOT), env=env, capture_output=True, text=True, timeout=60,
    )
    assert r_dry.returncode == 0, r_dry.stderr
    data_dry = json.loads(r_dry.stdout)
    assert data_dry['dry_run'] is True
    assert data_dry['summary']['pending_cleanup_count'] == 2
    assert (root / 'images' / 'legacy_thumb.webp').exists()

    # --apply
    r_apply = subprocess.run(
        [sys.executable, script, '--upload-folder', str(root), '--apply', '--json'],
        cwd=str(PROJECT_ROOT), env=env, capture_output=True, text=True, timeout=60,
    )
    assert r_apply.returncode == 0, r_apply.stderr
    data_apply = json.loads(r_apply.stdout)
    assert data_apply['deleted_count'] == 2
    assert not (root / 'images' / 'legacy_thumb.webp').exists()
    assert not (root / 'optimized' / 'orphan_medium.webp').exists()
