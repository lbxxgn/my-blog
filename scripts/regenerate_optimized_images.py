#!/usr/bin/env python3
"""按新的「按宽度分档」规则重新生成已有图片的优化版本。

背景：旧规则把每档图片塞进固定外框（600x400 / 1200x800 / 1920x1280），
竖图会被高度上限压得很窄（1170x2532 的截图 medium 只剩 185px 宽），
高分屏显示发虚。新规则只限制宽度，高度按比例缩放。

默认只处理「有档位宽度不足」的记录（例如竖图），处理完再跑一次就是空操作；
``--all`` 会忽略检查、重生成所有已完成记录。

用法：
    python scripts/regenerate_optimized_images.py --dry-run
    python scripts/regenerate_optimized_images.py --limit 200
    python scripts/regenerate_optimized_images.py --all

脚本可以重复执行，也可以分批执行；完成后重启服务让图片尺寸缓存失效。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PIL import Image  # noqa: E402

from backend.utils.image_processor import IMAGE_SIZES, generate_image_sizes, resize_to_size  # noqa: E402
from backend.utils.media_paths import storage_path_to_abs  # noqa: E402
from backend.models import get_db_context  # noqa: E402

UPLOADS_DIR = PROJECT_ROOT / 'static' / 'uploads'
OUTPUT_DIR = UPLOADS_DIR / 'optimized'
# 与 IMAGE_SIZES 保持同源，新增档位自动纳入检查与数据库更新（含 feed_path）
TRACKED_SIZES = tuple(IMAGE_SIZES.keys())


def load_rows():
    with get_db_context() as conn:
        return [dict(row) for row in conn.execute(
            '''
            SELECT *
            FROM optimized_images
            WHERE status = 'completed'
            ORDER BY id ASC
            '''
        ).fetchall()]


def expected_dimensions(image_path: Path) -> dict[str, tuple[int, int]]:
    with Image.open(image_path) as img:
        if img.mode != 'RGB':
            img = img.convert('RGB')
        return {
            name: resize_to_size(img, max_width, max_height).size
            for name, (max_width, max_height) in IMAGE_SIZES.items()
        }


def file_size(path: str | None) -> int:
    if not path:
        return 0
    p = Path(path)
    return p.stat().st_size if p.exists() else 0


def resolve_original(original_path: str | None) -> Path | None:
    """把库里的原图路径解析成当前机器上真实存在的文件。

    支持 017 迁移后的相对路径（相对 BASE_DIR）和历史绝对路径；若站点迁过目录
    导致旧路径失效，按文件名回落到当前 uploads/images 目录。
    """
    if not original_path:
        return None
    for candidate in (Path(original_path), storage_path_to_abs(original_path)):
        if candidate is not None and candidate.exists():
            return candidate
    fallback = UPLOADS_DIR / 'images' / Path(original_path).name
    return fallback if fallback.exists() else None


def is_outdated(row: dict, expected: dict[str, tuple[int, int]]) -> bool:
    for size in TRACKED_SIZES:
        expected_width, expected_height = expected[size]
        path = row.get(f'{size}_path')
        if not path or not Path(path).exists():
            return True
        try:
            with Image.open(path) as img:
                if (img.width, img.height) != (expected_width, expected_height):
                    return True
        except Exception:
            return True
    return False


def regenerate(row: dict, original: Path) -> bool:
    result = generate_image_sizes(str(original), str(OUTPUT_DIR))
    values = [result.get(size) for size in TRACKED_SIZES]
    if not any(values):
        print('  跳过（未生成任何尺寸）')
        return False

    original_size = file_size(str(original))
    optimized_size = sum(file_size(p) for p in values)
    assignments = ', '.join(f'{size}_path = ?' for size in TRACKED_SIZES)

    with get_db_context() as conn:
        conn.execute(
            f'''
            UPDATE optimized_images
            SET {assignments},
                original_size = ?, optimized_size = ?,
                status = 'completed', error_message = NULL,
                completed_at = CURRENT_TIMESTAMP
            WHERE id = ?
            ''',
            (*values, original_size, optimized_size, row['id']),
        )
        conn.commit()
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run', action='store_true', help='只统计，不写文件、不改库')
    parser.add_argument('--all', action='store_true', help='不检查尺寸，重生成所有已完成记录')
    parser.add_argument('--limit', type=int, default=None, help='本次最多处理多少条')
    args = parser.parse_args()

    rows = load_rows()
    if not rows:
        print('没有需要处理的记录。')
        return

    processed = 0
    outdated = 0
    scanned = 0
    skipped = 0
    failed = 0
    for index, row in enumerate(rows, start=1):
        if args.limit and outdated >= args.limit:
            break
        scanned = index
        original = resolve_original(row.get('original_path'))
        print(f'[{index}/{len(rows)}] {row.get("original_path")}')
        if original is None:
            print('  跳过（原图不存在）')
            skipped += 1
            continue

        try:
            expected = expected_dimensions(original)
        except Exception as exc:
            print(f'  跳过（原图无法读取）: {exc}')
            skipped += 1
            continue

        needs_update = args.all or is_outdated(row, expected)
        if not needs_update:
            continue

        outdated += 1
        if args.dry_run:
            print(f'  需要更新，目标尺寸: {expected}')
            continue

        if regenerate(row, original):
            processed += 1
            print(f'  已更新: {expected}')
        else:
            failed += 1

    print()
    print(f'检查 {scanned} 条，需要更新 {outdated} 条，实际更新 {processed} 条。')
    if skipped:
        print(f'跳过 {skipped} 条（原图缺失或无法读取）。')
    if failed:
        print(f'失败 {failed} 条（生成时报错，可加 --all 重试）。')
    if args.dry_run:
        print('（dry-run：未写入任何文件）')
    elif processed:
        print('完成。建议重启服务，让图片尺寸缓存失效。')
    if failed:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
