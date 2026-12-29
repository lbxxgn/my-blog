"""个人智能体统一检索索引（036）：FTS5 索引与同步触发器（按 SQLite 能力自动选择分词器）。

分词器探测：在独立的内存 SQLite 连接里实测编译支持（不受目标库事务影响）：
1. 优先 `trigram`（SQLite ≥ 3.34，中文任意 ≥3 字子串 BM25）；
2. 不支持则退到通用的 `unicode61`（中文子串召回由按用户过滤后的 bigram LIKE 通道承担）；
3. 若运行环境连 FTS5 都未编译，则不建虚拟表和触发器，检索自动走 LIKE + 向量 RRF，迁移仍正常成功。

rowid 偏移约定：
- posts（博客与知识库文档共用 posts 表）：rowid = id
- journal_entries：rowid = 100000000 + id
- cards：rowid = 200000000 + id
- card_annotations：rowid = 300000000 + id（038 新增；此处统一纳入管理，保证重跑 036 不遗留孤儿触发器）
权限与可见性始终在查询回表时按各业务表实时过滤，不依赖 FTS 存储的冗余字段。
"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.migrations._utils import run_cli, transaction
from backend.utils.sqlite_schema import table_exists

JOURNAL_OFFSET = 100_000_000
CARD_OFFSET = 200_000_000
ANNOTATION_OFFSET = 300_000_000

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
    ('card_annotations', 'INSERT', "INSERT INTO agent_search_fts(rowid, title, body) VALUES (300000000 + NEW.id, COALESCE(NEW.source_url,''), COALESCE(NEW.annotation_text,'') || ' ' || COALESCE(NEW.note,''));"),
    ('card_annotations', 'UPDATE', "DELETE FROM agent_search_fts WHERE rowid = 300000000 + OLD.id; INSERT INTO agent_search_fts(rowid, title, body) VALUES (300000000 + NEW.id, COALESCE(NEW.source_url,''), COALESCE(NEW.annotation_text,'') || ' ' || COALESCE(NEW.note,''));"),
    ('card_annotations', 'DELETE', "DELETE FROM agent_search_fts WHERE rowid = 300000000 + OLD.id;"),
]


def _probe_tokenizer(tokenizer):
    """用内存库实测当前 Python 链接的 SQLite 是否支持指定 FTS5 分词器。"""
    conn = sqlite3.connect(':memory:')
    try:
        conn.execute(f"CREATE VIRTUAL TABLE _probe_fts USING fts5(x, tokenize='{tokenizer}')")
        return True
    except sqlite3.DatabaseError:
        return False
    finally:
        conn.close()


def _drop_existing(conn):
    for table, event, _body in TRIGGERS:
        conn.execute(f'DROP TRIGGER IF EXISTS trg_agent_fts_{table}_{event.lower()}')
    conn.execute('DROP TABLE IF EXISTS agent_search_fts')


def migrate():
    # 不在事务里直接探测建表，避免异常留半成品；先探测再进事务原子建索引
    tokenizer = None
    if _probe_tokenizer('trigram'):
        tokenizer = 'trigram'
    elif _probe_tokenizer('unicode61'):
        tokenizer = 'unicode61'

    with transaction() as conn:
        _drop_existing(conn)
        if tokenizer is not None:
            conn.execute(
                f"CREATE VIRTUAL TABLE agent_search_fts USING fts5(title, body, tokenize='{tokenizer}')"
            )
            for table, event, body in TRIGGERS:
                if not table_exists(conn, table):
                    continue
                trigger_name = f'trg_agent_fts_{table}_{event.lower()}'
                conn.execute(
                    f'CREATE TRIGGER {trigger_name} AFTER {event} ON {table} BEGIN {body} END'
                )
            conn.execute('INSERT INTO agent_search_fts(rowid, title, body) SELECT id, COALESCE(title,\'\'), COALESCE(content,\'\') FROM posts')
            if table_exists(conn, 'journal_entries'):
                conn.execute('INSERT INTO agent_search_fts(rowid, title, body) SELECT 100000000 + id, entry_date, COALESCE(clean_text,\'\') FROM journal_entries')
            if table_exists(conn, 'cards'):
                conn.execute('INSERT INTO agent_search_fts(rowid, title, body) SELECT 200000000 + id, COALESCE(title,\'\'), COALESCE(content,\'\') FROM cards')
            if table_exists(conn, 'card_annotations'):
                conn.execute("INSERT INTO agent_search_fts(rowid, title, body) SELECT 300000000 + id, COALESCE(source_url,''), COALESCE(annotation_text,'') || ' ' || COALESCE(note,'') FROM card_annotations")

    if tokenizer == 'trigram':
        print('✅ 个人智能体统一检索索引（036）已建立（trigram 分词）并完成存量回填')
    elif tokenizer == 'unicode61':
        print('✅ 个人智能体统一检索索引（036）已建立（当前 SQLite 无 trigram，降级 unicode61 + bigram LIKE 混合检索）并完成存量回填')
    else:
        print('✅ 当前 SQLite 无 FTS5 支持，036 跳过虚拟索引表；检索将使用 LIKE + 向量混合模式')
    return True


if __name__ == '__main__':
    sys.exit(run_cli(migrate, '个人智能体统一检索索引 - 数据库迁移'))
