"""图片优化体系残留清理（历史单文件产物、孤儿优化图、失效 DB 记录与旧尺寸检测）。

与 ``backend.services.media_cleanup``（清理正文失效图片标签）和
``find_orphan_uploads``（清理无引用上传文件）互补，专门处理图片优化链路遗留：

1. ``legacy_files``：``images/`` 下的旧单文件方案产物 ``*_optimized.webp``（旧
   ``optimize_image``）与 ``*_thumb.webp``（旧 ``create_thumbnail`` 150×150），
   已无任何数据库/正文引用时清理。
2. ``orphan_optimized``：``optimized/`` 下无任何引用的孤儿 WebP / 中断残留的
   ``*.tmp`` 文件（受保护的 HDR 母版不会被误判）。
3. ``dangling_records``：``optimized_images`` 中原图已不存在的失效记录及其仍存在
   的优化文件；默认只报告，显式开启 ``prune_dangling_records`` 才在备份数据库后
   删除（仍被正文等业务引用的优化文件只删记录、保留文件）。
4. ``stale_records``（可选检测）：旧固定外框规则遗留的过窄/尺寸不符优化图
   （如竖图 ``medium`` 仅 185px 宽），只提示运行 ``scripts/regenerate_optimized_images.py``
   重生成，绝不自动删除。

删除动作仅允许作用于 ``upload_folder`` 目录内的文件，防止脏路径越界。
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path

from backend.utils.image_cleanup import (
    collect_referenced_file_names,
    is_protected_master_file,
)
from backend.utils.media_paths import storage_path_to_abs

logger = logging.getLogger(__name__)

__all__ = [
    'LEGACY_IMAGE_SUFFIXES',
    'OPTIMIZED_SIZE_KEYS',
    'expected_dimensions',
    'find_image_residue',
    'cleanup_image_residue',
]

# 旧版单文件方案的文件后缀（仅存在于 images/ 目录）
LEGACY_IMAGE_SUFFIXES = ('_optimized.webp', '_thumb.webp')
OPTIMIZED_SIZE_KEYS = ('thumbnail', 'medium', 'large', 'feed')
STALE_SAMPLE_LIMIT = 20


def expected_dimensions(orig_width, orig_height, image_sizes):
    """按 ``resize_to_size`` 同款规则计算各档预期尺寸（只算数值，不缩放图像）。"""
    result = {}
    if not orig_width or not orig_height:
        return result
    for name, (max_width, max_height) in image_sizes.items():
        width = min(int(max_width), orig_width) if max_width else orig_width
        height = max(1, round(orig_height * width / orig_width))
        if max_height and height > max_height:
            height = max(1, int(max_height))
            width = max(1, round(orig_width * height / orig_height))
        result[name] = (width, height)
    return result


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _resolve_stored_path(stored):
    if not stored:
        return None
    p = Path(str(stored))
    if p.is_absolute():
        return p
    return storage_path_to_abs(str(stored))


def _row_dict(row):
    return dict(row) if hasattr(row, 'keys') else {}


def _image_dimensions_readonly(path: Path):
    try:
        from PIL import Image
        with Image.open(path) as img:
            return img.width, img.height
    except Exception:
        return None


def _load_optimized_records(conn):
    try:
        rows = conn.execute('SELECT * FROM optimized_images ORDER BY id ASC').fetchall()
    except sqlite3.OperationalError:
        return []
    return [_row_dict(r) for r in rows]


def _record_file_entries(record):
    """返回记录各档位 [(size_key, stored_path)]。"""
    entries = []
    for key in OPTIMIZED_SIZE_KEYS:
        val = record.get(f'{key}_path')
        if val:
            entries.append((key, str(val)))
    return entries


def _check_stale_records(records, upload_root, sizes):
    """检测历史旧规则产物（尺寸与当前 IMAGE_SIZES 规则不一致）。"""
    stale = []
    for rec in records:
        if rec.get('status') != 'completed':
            continue
        original_abs = _resolve_stored_path(rec.get('original_path'))
        if not original_abs or not original_abs.is_file():
            continue
        orig_dims = _image_dimensions_readonly(original_abs)
        if not orig_dims:
            continue
        expected = expected_dimensions(orig_dims[0], orig_dims[1], sizes)
        mismatches = []
        for key, stored in _record_file_entries(rec):
            if key not in expected:
                continue
            file_abs = _resolve_stored_path(stored)
            if not file_abs or not file_abs.is_file():
                continue
            actual = _image_dimensions_readonly(file_abs)
            if actual and tuple(actual) != expected[key]:
                mismatches.append({
                    'size': key,
                    'actual': list(actual),
                    'expected': list(expected[key]),
                })
        if mismatches:
            stale.append({
                'id': rec.get('id'),
                'original_path': rec.get('original_path'),
                'mismatches': mismatches,
            })
    return stale


def find_image_residue(conn=None, upload_folder=None, check_stale=False, sizes=None):
    """扫描图片优化残留，返回只读报告（不修改磁盘与数据库）。

    Args:
        conn: 可选数据库连接（带 Row 或普通连接均可）；不传则自动获取。
        upload_folder: 可选上传根目录（默认 ``config.UPLOAD_FOLDER``）。
        check_stale: 是否读取图片尺寸检测旧规则产物。
        sizes: 可选尺寸规则字典（默认 ``IMAGE_SIZES``）。
    """
    from backend.config import UPLOAD_FOLDER
    from backend.models import get_db_context

    if sizes is None:
        from backend.utils.image_processor import IMAGE_SIZES
        sizes = IMAGE_SIZES

    root = Path(upload_folder or UPLOAD_FOLDER)
    images_dir = root / 'images'
    optimized_dir = root / 'optimized'

    ctx = nullcontext(conn) if conn is not None else get_db_context()
    with ctx as active_conn:
        all_referenced = collect_referenced_file_names(active_conn)
        business_referenced = collect_referenced_file_names(
            active_conn, exclude_tables=('optimized_images',))
        records = _load_optimized_records(active_conn)

    def _entry(path: Path):
        return {
            'path': str(path),
            'rel': str(path.relative_to(root)) if _is_within(path, root) else path.name,
            'name': path.name,
            'size': _file_size(path),
        }

    # 1) 旧单文件方案产物（images/ 下 *_optimized.webp / *_thumb.webp）
    legacy_files = []
    skipped_referenced = 0
    if images_dir.is_dir():
        for p in sorted(images_dir.iterdir()):
            if not p.is_file():
                continue
            if not p.name.lower().endswith(LEGACY_IMAGE_SUFFIXES):
                continue
            if p.name in all_referenced or is_protected_master_file(p.name, all_referenced):
                skipped_referenced += 1
                continue
            item = _entry(p)
            item['reason'] = '旧单文件方案产物（无任何引用）'
            legacy_files.append(item)

    # 2) 原图已丢失的失效记录
    dangling_records = []
    for rec in records:
        original_abs = _resolve_stored_path(rec.get('original_path'))
        if original_abs and original_abs.is_file():
            continue
        existing_files = []
        for key, stored in _record_file_entries(rec):
            file_abs = _resolve_stored_path(stored)
            if not file_abs or not file_abs.is_file():
                continue
            within = _is_within(file_abs, root)
            entry = _entry(file_abs) if within else {
                'path': str(file_abs), 'rel': file_abs.name, 'name': file_abs.name,
                'size': _file_size(file_abs),
            }
            entry['size_key'] = key
            entry['within_upload_root'] = within
            entry['referenced_by_business'] = file_abs.name in business_referenced
            existing_files.append(entry)
        dangling_records.append({
            'id': rec.get('id'),
            'original_path': rec.get('original_path'),
            'status': rec.get('status'),
            'files': existing_files,
        })

    # 3) optimized/ 目录下无任何 DB 引用的孤儿文件（含中断残留 .tmp）
    orphan_optimized = []
    if optimized_dir.is_dir():
        for p in sorted(optimized_dir.iterdir()):
            if not p.is_file():
                continue
            if p.name in all_referenced or is_protected_master_file(p.name, all_referenced):
                continue
            item = _entry(p)
            if p.name.endswith('.tmp'):
                item['reason'] = '优化写入中断残留的临时文件'
            else:
                item['reason'] = 'optimized/ 下无引用的孤儿文件'
            orphan_optimized.append(item)

    # 4) 可选：旧规则过窄/尺寸不符产物统计（只提示，不自动删除）
    stale_records = []
    if check_stale:
        stale_records = _check_stale_records(records, root, sizes)

    cleanup_items = legacy_files + orphan_optimized
    dangling_file_count = sum(len(r['files']) for r in dangling_records)
    dangling_bytes = sum(f['size'] for r in dangling_records for f in r['files'])
    summary = {
        'records_total': len(records),
        'legacy_count': len(legacy_files),
        'legacy_bytes': sum(f['size'] for f in legacy_files),
        'skipped_referenced_legacy': skipped_referenced,
        'orphan_optimized_count': len(orphan_optimized),
        'orphan_optimized_bytes': sum(f['size'] for f in orphan_optimized),
        'dangling_record_count': len(dangling_records),
        'dangling_file_count': dangling_file_count,
        'dangling_bytes': dangling_bytes,
        'stale_count': len(stale_records),
        'pending_cleanup_count': len(cleanup_items),
        'pending_cleanup_bytes': sum(f['size'] for f in cleanup_items),
    }

    return {
        'upload_root': str(root),
        'legacy_files': legacy_files,
        'orphan_optimized': orphan_optimized,
        'dangling_records': dangling_records,
        'stale_records': stale_records[:STALE_SAMPLE_LIMIT],
        'summary': summary,
    }


def _backup_database_file(backup_dir=None):
    """删除 DB 记录前用 SQLite 在线备份 API 做整库冷备，返回备份路径。"""
    import backend.config as config
    db_path = Path(config.DATABASE_URL.replace('sqlite:///', ''))
    if not db_path.is_file():
        return None
    target_dir = Path(backup_dir) if backup_dir else db_path.resolve().parent / 'backups'
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    target = target_dir / f'pre_prune_image_records_{stamp}.db'
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return str(target)


def cleanup_image_residue(dry_run=True, prune_dangling_records=False,
                          upload_folder=None, check_stale=False,
                          backup_database=True, backup_dir=None, sizes=None):
    """执行（或试运行）图片优化残留清理。

    Args:
        dry_run: True 时只扫描返回报告，不删文件、不改数据库。
        prune_dangling_records: 是否清理原图已丢失的失效优化记录及其独占优化文件。
        upload_folder: 可选上传根目录。
        check_stale: 是否同时检测旧规则过窄/尺寸不符产物（只报告）。
        backup_database: 删除 DB 记录前是否自动备份数据库（默认 True）。
        backup_dir: 可选备份目录（默认数据库同级 backups/）。
        sizes: 可选尺寸规则字典。
    """
    report = find_image_residue(upload_folder=upload_folder, check_stale=check_stale, sizes=sizes)
    report['dry_run'] = bool(dry_run)
    report['prune_dangling_records'] = bool(prune_dangling_records)

    files_to_delete = list(report['legacy_files']) + list(report['orphan_optimized'])
    record_ids_to_delete = []
    kept_business_files = []
    if prune_dangling_records:
        for rec in report['dangling_records']:
            record_ids_to_delete.append(rec['id'])
            for item in rec['files']:
                if not item.get('within_upload_root'):
                    continue
                if item.get('referenced_by_business'):
                    kept_business_files.append(item)
                    continue
                files_to_delete.append({
                    'path': item['path'],
                    'rel': item['rel'],
                    'name': item['name'],
                    'size': item['size'],
                    'reason': f"失效记录 #{rec['id']} 关联的优化文件",
                })

    # 按绝对路径去重，防止同一文件被重复删
    dedup = {}
    for item in files_to_delete:
        dedup.setdefault(item['path'], item)
    files_to_delete = list(dedup.values())

    deleted_files = []
    failed_files = []
    deleted_records = 0
    backup_file = None

    if not dry_run:
        root = Path(report['upload_root'])
        if record_ids_to_delete and backup_database:
            backup_file = _backup_database_file(backup_dir)
        for item in files_to_delete:
            target = Path(item['path'])
            if not _is_within(target, root):
                failed_files.append({**item, 'error': '目标不在上传目录内，已拒绝删除'})
                continue
            try:
                target.unlink()
                deleted_files.append(item)
            except FileNotFoundError:
                continue
            except OSError as exc:
                failed_files.append({**item, 'error': str(exc)})

        if record_ids_to_delete:
            from backend.models import get_db_context
            placeholders = ','.join('?' for _ in record_ids_to_delete)
            with get_db_context() as conn:
                cur = conn.execute(
                    f'DELETE FROM optimized_images WHERE id IN ({placeholders})',
                    record_ids_to_delete,
                )
                deleted_records = cur.rowcount or 0

    report['planned_file_deletes'] = files_to_delete
    report['planned_record_deletes'] = record_ids_to_delete
    report['kept_business_referenced_files'] = kept_business_files
    report['deleted_files'] = deleted_files
    report['failed_files'] = failed_files
    report['deleted_count'] = len(deleted_files)
    report['deleted_bytes'] = sum(item['size'] for item in deleted_files)
    report['deleted_records'] = deleted_records
    report['backup_file'] = backup_file
    return report
