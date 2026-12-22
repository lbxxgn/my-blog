"""optimized_images 路径规范化：绝对路径 -> 相对项目根目录，并回填缺失的 feed_path。

背景：表里 original_path / *_path 存的是绝对路径；项目从 simple-blog 搬到
my-blog 后 52 条记录的 original_path 全部指向旧目录，优化图查找静默失败。
统一改成相对 BASE_DIR 的路径后，项目换目录只要 uploads 跟着走就仍然能命中。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.config import BASE_DIR
from backend.migrations._utils import db_path, run_cli, transaction
from backend.utils.media_paths import to_storage_path
from backend.utils.sqlite_schema import add_columns_if_missing

SIZE_COLUMNS = ('thumbnail_path', 'medium_path', 'large_path', 'feed_path')


def _short_hash(original_path):
    """从原图文件名（timestamp_<hash>.ext）取优化文件名用的短哈希。"""
    name = Path(str(original_path or '').replace('\\', '/')).name
    stem = name.rsplit('.', 1)[0]
    if '_' in stem:
        return stem.rsplit('_', 1)[-1]
    return None


def _exists(rel):
    return bool(rel) and not rel.startswith('/') and (BASE_DIR / rel).is_file()


def migrate():
    path = db_path()
    if not path.exists():
        raise RuntimeError(f'数据库文件不存在: {path}')

    with transaction(path) as conn:
        # 旧库/新装库的 optimized_images 表可能没有 feed_path 列（004 迁移里未定义）
        conn.row_factory = __import__('sqlite3').Row
        if add_columns_if_missing(conn, 'optimized_images', [('feed_path', 'TEXT')]):
            print("   ✅ 添加字段: feed_path")

        rows = conn.execute('''
            SELECT id, original_path, thumbnail_path, medium_path, large_path, feed_path
            FROM optimized_images
        ''').fetchall()

        updated = 0
        for row in rows:
            updates = {}

            orig_rel = to_storage_path(row['original_path'])
            if orig_rel and orig_rel != row['original_path']:
                updates['original_path'] = orig_rel

            short_hash = _short_hash(row['original_path'])
            for col in SIZE_COLUMNS:
                raw = row[col]
                rel = to_storage_path(raw) if raw else None

                # 旧目录 / 旧哈希命名的文件已不存在时，按原图短哈希找现文件
                if (not rel or not _exists(rel)) and short_hash:
                    size = col[:-len('_path')]
                    candidate = f'static/uploads/optimized/{short_hash}_{size}.webp'
                    if _exists(candidate):
                        rel = candidate

                if rel and not _exists(rel) and (raw or '').startswith('/'):
                    # 陈旧绝对路径且没有对应文件：清空，避免拿着失效路径误判
                    updates[col] = None
                elif rel and rel != raw:
                    updates[col] = rel

            if updates:
                assignments = ', '.join(f'{k} = ?' for k in updates)
                conn.execute(
                    f'UPDATE optimized_images SET {assignments} WHERE id = ?',
                    (*updates.values(), row['id']),
                )
                updated += 1

        print(f"   ✅ 规范化 {updated}/{len(rows)} 条优化图记录路径")

    print("✅ 优化图路径规范化迁移完成")
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '优化图路径规范化 - 数据库迁移'))