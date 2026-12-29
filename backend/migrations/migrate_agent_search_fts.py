"""个人智能体统一检索索引（036）：trigram FTS5 表与 posts/journal_entries/cards 自动同步触发器。

rowid 偏移约定：
- posts（博客与知识库文档共用 posts 表）：rowid = id
- journal_entries：rowid = 100000000 + id
- cards：rowid = 200000000 + id
权限与可见性始终在查询回表时按各业务表实时过滤，不依赖 FTS 存储的冗余字段。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction
from backend.utils.sqlite_schema import table_exists

TRIGGERS = [
    ('posts', 'INSERT', "INSERT INTO agent_search_fts(rowid, title, body) VALUES (NEW.id, COALESCE(NEW.title,''), COALESCE(NEW.content,''));"),
    ('posts', 'UPDATE', "DELETE FROM agent_search_fts WHERE rowid = OLD.id; INSERT INTO agent_search_fts(rowid, title, body) VALUES (NEW.id, COALESCE(NEW.title,''), COALESCE(NEW.content,''));"),
    ('posts', 'DELETE', "DELETE FROM agent_search_fts WHERE rowid = OLD.id;"),
    ('journal_entries', 'INSERT', "INSERT INTO agent_search_fts(rowid, title, body) VALUES (100000000 + NEW.id, NEW.entry_date, COALESCE(NEW.clean_text,''));"),
    ('journal_entries', 'UPDATE', "DELETE FROM agent_search_fts WHERE rowid = 100000000 + OLD.id; INSERT INTO agent_search_fts(rowid, title, body) VALUES (100000000 + NEW.id, NEW.entry_date, COALESCE(NEW.clean_text,''));"),
    ('journal_entries', 'DELETE', "DELETE FROM agent_search_fts WHERE rowid = 100000000 + OLD.id;"),
    ('cards', 'INSERT', "INSERT INTO agent_search_fts(rowid, title, body) VALUES (200000000 + NEW.id, COALESCE(NEW.title,''), COALESCE(NEW.content,''));"),
    ('cards', 'UPDATE', "DELETE FROM agent_search_fts WHERE rowid = 200000000 + OLD.id; INSERT INTO agent_search_fts(rowid, title, body) VALUES (200000000 + NEW.id, COALESCE(NEW.title,''), COALESCE(NEW.content,''));"),
    ('cards', 'DELETE', "DELETE FROM agent_search_fts WHERE rowid = 200000000 + OLD.id;"),
]


def migrate():
    with transaction() as conn:
        conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS agent_search_fts USING fts5(title, body, tokenize='trigram')"
        )
        for table, event, body in TRIGGERS:
            trigger_name = f'trg_agent_fts_{table}_{event.lower()}'
            if not table_exists(conn, table):
                continue
            conn.execute(f'DROP TRIGGER IF EXISTS {trigger_name}')
            conn.execute(
                f'CREATE TRIGGER {trigger_name} AFTER {event} ON {table} BEGIN {body} END'
            )
        conn.execute('DELETE FROM agent_search_fts')
        conn.execute('INSERT INTO agent_search_fts(rowid, title, body) SELECT id, COALESCE(title,\'\'), COALESCE(content,\'\') FROM posts')
        if table_exists(conn, 'journal_entries'):
            conn.execute('INSERT INTO agent_search_fts(rowid, title, body) SELECT 100000000 + id, entry_date, COALESCE(clean_text,\'\') FROM journal_entries')
        if table_exists(conn, 'cards'):
            conn.execute('INSERT INTO agent_search_fts(rowid, title, body) SELECT 200000000 + id, COALESCE(title,\'\'), COALESCE(content,\'\') FROM cards')
    print('✅ 个人智能体统一检索索引（036）已建立并完成存量回填')
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '个人智能体统一检索索引 - 数据库迁移'))
