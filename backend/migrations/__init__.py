"""
版本化数据库迁移运行器

通过 `schema_migrations` 表跟踪已应用的迁移，避免重复执行；
新迁移只需在 MIGRATIONS 注册表中追加一项。

使用方式：
    python -m backend.migrations          # 应用所有待执行迁移
    python -m backend.migrations status   # 查看迁移状态

注册新迁移：
    1. 在本目录新建 migrate_xxx.py，提供 migrate() 函数（必须幂等）
    2. 在下方 MIGRATIONS 末尾追加 (version, 描述, 模块名, 函数名)
"""
import importlib
import logging
import os
import sqlite3
import sys
from pathlib import Path

# 迁移是运维 CLI，不需要 Web 会话密钥；避免生产环境因 SECRET_KEY 未就绪而无法执行迁移。
# 必须在 import backend.config 之前设置，因为 config 在导入时会做安全校验。
os.environ.setdefault('SKIP_SECRET_KEY_CHECK', '1')

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
try:
    from dotenv import load_dotenv
    load_dotenv(_PROJECT_ROOT / '.env', override=False)
except ImportError:
    print('⚠️  未安装 python-dotenv，跳过 .env 加载；请确保 DATABASE_URL 等变量已在环境中。')

sys.path.append(str(Path(__file__).resolve().parents[2]))

import backend.config as config

# (version, 描述, 模块名, 入口函数名) —— 只追加，勿修改已有条目
MIGRATIONS = [
    ('000_baseline', '基础 schema（新建空库时使用）', 'backend.migrations.migrate_baseline', 'migrate'),
    ('001_multiauthor', '用户表多作者字段', 'backend.migrations.migrate_multiauthor', 'migrate_database'),
    ('002_knowledge_base', '知识库独立空间与树形分类', 'backend.migrations.migrate_knowledge_base', 'migrate'),
    ('003_drafts', '草稿同步表', 'backend.migrations.migrate_drafts', 'migrate'),
    ('004_image_optimization', '图片优化记录表', 'backend.migrations.migrate_image_optimization', 'migrate'),
    ('005_ai_features', 'AI 配置与历史表', 'backend.migrations.migrate_ai_features', 'migrate_database'),
    ('006_access_control', '文章访问控制字段', 'backend.migrations.migrate_add_access_control', 'migrate'),
    ('007_add_post_type', '文章类型字段', 'backend.migrations.migrate_add_post_type', 'migrate'),
    ('008_ai_provider_cleanup', 'AI 提供商清理与 ai_base_url 字段', 'backend.migrations.migrate_ai_provider_cleanup', 'migrate'),
    ('009_embeddings', '向量嵌入表与用户 Embedding 配置', 'backend.migrations.migrate_embeddings', 'migrate'),
    ('010_site_settings', '站点配置表（自定义站点图标等）', 'backend.migrations.migrate_site_settings', 'migrate'),
    ('011_content_format', '存量文章 content_format 标注纠偏（检测真实格式）', 'backend.migrations.migrate_content_format', 'migrate'),
    ('012_ai_catalog', 'AI 提供商与模型目录表', 'backend.migrations.migrate_ai_catalog', 'migrate'),
    ('013_p1_features', '定时发布、软删除、修订历史与多草稿设备', 'backend.migrations.migrate_p1_features', 'migrate'),
    ('014_draft_unique_index', '修正 drafts 唯一索引以支持多设备草稿', 'backend.migrations.migrate_draft_unique_index', 'migrate'),
    ('015_background_tasks', '持久化后台任务队列', 'backend.migrations.migrate_background_tasks', 'migrate'),
    ('016_drop_duplicate_index', '移除冗余索引 idx_post_type', 'backend.migrations.migrate_drop_duplicate_index', 'migrate'),
    ('017_optimized_image_paths', '优化图路径规范化（绝对路径改相对路径并回填 feed_path）', 'backend.migrations.migrate_optimized_image_paths', 'migrate'),
    ('018_companion', '个人成长伴侣设置、记忆、证据与单篇对话', 'backend.migrations.migrate_companion', 'migrate'),
    ('019_companion_phase2', '伴侣自由对话、历史引用、记忆事件与月度回顾', 'backend.migrations.migrate_companion_phase2', 'migrate'),
    ('020_companion_phase3', '伴侣完整自我画像与决策卡片闭环', 'backend.migrations.migrate_companion_phase3', 'migrate'),
    ('021_companion_understanding', '伴侣证据观察、反证假设、正式纠正与来源过滤', 'backend.migrations.migrate_companion_understanding', 'migrate'),
    ('022_companion_living_map', '伴侣相处规则、误读笔记、回路例外、长期问题、盲评与主动回看', 'backend.migrations.migrate_companion_living_map', 'migrate'),
    ('023_companion_voice', '伴侣人设提示、思考强度档位与伴侣专用对话模型', 'backend.migrations.migrate_companion_voice', 'migrate'),
    ('024_companion_agent_memory', '伴侣 Agentic 记忆、反思审计日志与气泡反馈', 'backend.migrations.migrate_companion_memory', 'migrate'),
    ('025_companion_memory_evolution', '伴侣记忆自进化：playbook计数/时序替代/快照回滚/状态表', 'backend.migrations.migrate_companion_memory_evolution', 'migrate'),
    ('026_companion_user_profile', '伴侣用户资料卡：称呼与关于我信息', 'backend.migrations.migrate_companion_user_profile', 'migrate'),
    ('027_companion_profile_sources', '完整画像来源统计：资料卡与记忆数量', 'backend.migrations.migrate_companion_profile_sources', 'migrate'),
    ('028_companion_legacy_cleanup', '清理旧版候选记忆表、旧断言列与旧队列任务', 'backend.migrations.migrate_companion_legacy_cleanup', 'migrate'),
    ('029_user_ai_providers', '用户多供应商 AI 配置（每用户可保存多个供应商密钥并切换当前模型）', 'backend.migrations.migrate_user_ai_providers', 'migrate'),
    ('030_ai_provider_api_key', '供应商目录增加加密 API 密钥字段（ai_providers.api_key）', 'backend.migrations.migrate_ai_provider_api_key', 'migrate'),
    ('031_drop_user_ai_providers', '移除冗余的用户多供应商密钥表，密钥统一挂在供应商上', 'backend.migrations.migrate_drop_user_ai_providers', 'migrate'),
    ('032_remove_custom_provider', '移除内置自定义 (OpenAI 兼容) 供应商种子', 'backend.migrations.migrate_remove_custom_provider', 'migrate'),
    ('033_task_queue_priority', '后台任务队列优先级列与索引（配合 running 租约回收）', 'backend.migrations.migrate_task_queue_priority', 'migrate'),
    ('034_agent_platform', '个人智能体平台：模型分层/推送配置、agent_runs 审计、提醒与定时幂等表', 'backend.migrations.migrate_agent_platform', 'migrate'),
    ('035_agent_journal_goals', '个人智能体日常事件流 journal_entries（含 FTS）与目标 goals', 'backend.migrations.migrate_agent_journal_goals', 'migrate'),
    ('036_agent_search_fts', '个人智能体统一 trigram FTS5 检索索引与同步触发器', 'backend.migrations.migrate_agent_search_fts', 'migrate'),
    ('037_fix_posts_fts_triggers', '恢复 posts_fts 标准外部内容同步触发器并重建全文索引', 'backend.migrations.migrate_fix_posts_fts_triggers', 'migrate'),
    ('038_agent_autonomy', '智能体自主性：周期任务、周期重复提醒、发布确认令牌、多会话归档与批注检索索引', 'backend.migrations.migrate_agent_autonomy', 'migrate'),
    ('039_agent_vision_copilot', '智能体视觉多模态开关 vision_enabled（auto/on/off）与编辑器副驾驶', 'backend.migrations.migrate_agent_vision_copilot', 'migrate'),
    ('040_unify_content_model', '统一内容模型：文章/日常随记/知识库三类型，废弃卡片表并迁移旧日常速记', 'backend.migrations.migrate_unify_content_model', 'migrate'),
    ('041_ai_model_temperature', 'AI 模型固定温度：ai_models 增加 temperature（NULL=跟随场景，数值=固定温度）', 'backend.migrations.migrate_ai_model_temperature', 'migrate'),
]


def get_db_path():
    return config.DATABASE_URL.replace('sqlite:///', '')


def ensure_migrations_table(conn):
    """创建迁移版本记录表"""
    conn.execute('''
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    conn.commit()


def get_applied_versions(conn):
    ensure_migrations_table(conn)
    rows = conn.execute('SELECT version FROM schema_migrations').fetchall()
    return {row[0] for row in rows}


def apply_migrations(verbose=True):
    """应用所有未执行的迁移，返回 (成功数, 跳过数, 失败列表)"""
    Path(get_db_path()).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(get_db_path())
    try:
        applied = get_applied_versions(conn)
        done = skipped = 0
        failed = []

        for version, description, module_name, func_name in MIGRATIONS:
            if version in applied:
                if verbose:
                    print(f"⏭️  {version} {description}（已应用，跳过）")
                skipped += 1
                continue

            if verbose:
                print(f"▶️  {version} {description}...")
            try:
                module = importlib.import_module(module_name)
                getattr(module, func_name)()
                conn.execute(
                    'INSERT INTO schema_migrations (version) VALUES (?)',
                    (version,))
                conn.commit()
                done += 1
            except Exception as e:
                conn.rollback()
                failed.append((version, str(e)))
                print(f"❌ {version} 迁移失败: {e}")
                break  # 后续迁移可能依赖前一个，失败即停止

        if verbose:
            print(f"\n迁移完成: 新应用 {done} 个，跳过 {skipped} 个" +
                  (f"，失败 {len(failed)} 个" if failed else ""))
        return done, skipped, failed
    finally:
        conn.close()


def print_status():
    """打印迁移状态"""
    Path(get_db_path()).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(get_db_path())
    try:
        applied = get_applied_versions(conn)
        for version, description, _, _ in MIGRATIONS:
            mark = '✅' if version in applied else '⬜'
            print(f"{mark} {version} {description}")
    finally:
        conn.close()


def pending_versions():
    """返回尚未应用的迁移版本号；查询失败（如表未创建）时返回空列表，避免误判。"""
    try:
        from backend.models.db import get_db_context
        with get_db_context() as conn:
            applied = {row[0] for row in conn.execute('SELECT version FROM schema_migrations').fetchall()}
    except Exception as exc:
        logging.getLogger(__name__).warning('查询数据库迁移状态失败: %s', exc)
        return []
    return [item[0] for item in MIGRATIONS if item[0] not in applied]
