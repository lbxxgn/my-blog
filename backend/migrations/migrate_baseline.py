"""合并基线迁移：以终态 DDL 一次建立完整 schema 与初始种子数据。

本模块同时作为 ``models.init_db()`` 与运行器 ``000_baseline`` 的唯一建表实现，
避免维护两套容易漂移的表结构定义：

- 建表 DDL 来自 ``baseline_schema.STATEMENTS``（合并 000~041 终态导出，带 IF NOT EXISTS）；
- FTS 检索表 ``agent_search_fts`` 单独按当前 SQLite 能力探测分词器（trigram -> unicode61 -> 无），
  触发器 SQL 直接复用基线导出语句，保证支持的机器上与快照完全一致；
- 初始种子数据复用运行期现有的幂等初始化函数（内置 AI 目录与浏览器扩展默认分类）。
"""

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations.baseline_schema import STATEMENTS

_AGENT_FTS_TRIGGER_PREFIX = 'trg_agent_fts_'
_SUPPORTED_TOKENIZERS = ('trigram', 'unicode61')


def _probe_tokenizer(tokenizer):
    """用内存库实测当前 SQLite 是否支持指定 FTS5 分词器。"""
    conn = sqlite3.connect(':memory:')
    try:
        conn.execute(f"CREATE VIRTUAL TABLE _probe_fts USING fts5(x, tokenize='{tokenizer}')")
        return True
    except sqlite3.DatabaseError:
        return False
    finally:
        conn.close()


def _detect_tokenizer():
    for tok in _SUPPORTED_TOKENIZERS:
        if _probe_tokenizer(tok):
            return tok
    return None


def rebuild_agent_fts(conn, tokenizer=None):
    """按指定或自动探测的分词器重建 ``agent_search_fts`` 与 posts 同步触发器并回填存量。

    ``tokenizer`` 可显式传入 ``'trigram'`` / ``'unicode61'`` / ``'none'``（供测试构造降级环境）；
    传 ``None`` 时自动探测。返回实际使用的分词器（无则 ``'none'``）。
    """
    triggers = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE ?",
        (_AGENT_FTS_TRIGGER_PREFIX + '%',),
    ).fetchall()]
    for trg in triggers:
        conn.execute(f'DROP TRIGGER IF EXISTS "{trg}"')
    conn.execute('DROP TABLE IF EXISTS agent_search_fts')

    if tokenizer is None:
        chosen = _detect_tokenizer()
    elif tokenizer in _SUPPORTED_TOKENIZERS:
        chosen = tokenizer
    else:
        chosen = None

    if chosen is None:
        return 'none'

    create_sql = next(
        sql for typ, name, sql in STATEMENTS
        if typ == 'table' and name == 'agent_search_fts'
    )
    if chosen != 'trigram':
        create_sql = create_sql.replace("tokenize='trigram'", f"tokenize='{chosen}'")
    conn.execute(create_sql)

    for typ, name, sql in STATEMENTS:
        if typ == 'trigger' and name.startswith(_AGENT_FTS_TRIGGER_PREFIX):
            conn.execute(sql)

    # 回填存量（触发器对软删不做额外过滤，此处口径与触发器一致）
    conn.execute('''
        INSERT INTO agent_search_fts(rowid, title, body)
        SELECT id, COALESCE(title, ''), COALESCE(content, '')
        FROM posts
    ''')
    return chosen


def _seed_initial_data(conn):
    """在同一事务内写入幂等初始种子（内置 AI 目录与扩展默认分类），不使用高版本 UPSERT 语法。"""
    from backend.models.ai_catalog import _seed_default_catalog

    _seed_default_catalog(conn)

    row = conn.execute(
        "SELECT id FROM categories WHERE slug = ? AND space = 'knowledge' ORDER BY id LIMIT 1",
        ('external-collections',),
    ).fetchone()
    if row:
        category_id = row[0]
    else:
        cur = conn.execute(
            "INSERT INTO categories (name, parent_id, space, slug, description, sort_order) "
            "VALUES (?, NULL, 'knowledge', ?, ?, -100)",
            ('资料卡片（外部收藏素材）', 'external-collections', '浏览器扩展采集的外部网页与选段素材'),
        )
        category_id = cur.lastrowid

    value = str(category_id)
    updated = conn.execute(
        'UPDATE site_settings SET value = ?, updated_at = CURRENT_TIMESTAMP WHERE key = ?',
        (value, 'kb_extension_category_id'),
    )
    if updated.rowcount == 0:
        conn.execute(
            'INSERT INTO site_settings (key, value, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)',
            ('kb_extension_category_id', value),
        )


def apply_baseline_schema(db_path=None):
    """在给定 SQLite 路径（默认当前 DATABASE_URL）以单事务幂等建立终态 schema 与初始种子数据。"""
    import backend.config as config

    target = db_path or config.DATABASE_URL.replace('sqlite:///', '')
    Path(target).parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(target))
    conn.row_factory = sqlite3.Row
    try:
        conn.execute('''
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version TEXT PRIMARY KEY,
                applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        for typ, name, sql in STATEMENTS:
            if typ == 'table' and name == 'agent_search_fts':
                continue  # 由 rebuild_agent_fts 按环境分词器创建
            if typ == 'trigger' and name.startswith(_AGENT_FTS_TRIGGER_PREFIX):
                continue  # 由 rebuild_agent_fts 统一创建
            conn.execute(sql)
        rebuild_agent_fts(conn)
        _seed_initial_data(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate():
    """运行器入口：幂等建立完整终态 schema 与初始种子数据。"""
    apply_baseline_schema()
    print('✅ 基线 schema 已创建/校验（合并 000~041 终态结构）')
    return True


if __name__ == '__main__':
    migrate()
