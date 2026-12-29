"""修复文章外部内容 FTS5 同步（037）：恢复标准触发器并重建索引。

历史实现去掉触发器后改用 `DELETE FROM posts_fts WHERE rowid=?` 手维护，
而外部内容 FTS5（content='posts'）不支持普通 DELETE，导致每次写入都抛
`database disk image is malformed` 并被跳过，索引长期停留在旧状态。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction

TRIGGER_SQL = [
    '''
    CREATE TRIGGER IF NOT EXISTS posts_ai AFTER INSERT ON posts BEGIN
        INSERT INTO posts_fts(rowid, title, content) VALUES (new.id, new.title, new.content);
    END
    ''',
    '''
    CREATE TRIGGER IF NOT EXISTS posts_ad AFTER DELETE ON posts BEGIN
        INSERT INTO posts_fts(posts_fts, rowid, title, content) VALUES('delete', old.id, old.title, old.content);
    END
    ''',
    '''
    CREATE TRIGGER IF NOT EXISTS posts_au AFTER UPDATE ON posts BEGIN
        INSERT INTO posts_fts(posts_fts, rowid, title, content) VALUES('delete', old.id, old.title, old.content);
        INSERT INTO posts_fts(rowid, title, content) VALUES (new.id, new.title, new.content);
    END
    ''',
]


def migrate():
    with transaction() as conn:
        for name in ('posts_ai', 'posts_ad', 'posts_au'):
            conn.execute(f'DROP TRIGGER IF EXISTS {name}')
        for sql in TRIGGER_SQL:
            conn.execute(sql)
        conn.execute("INSERT INTO posts_fts(posts_fts) VALUES('rebuild')")
    print('✅ posts_fts 标准同步触发器已恢复并重建索引')
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '修复 posts_fts 全文索引同步 - 数据库迁移'))
