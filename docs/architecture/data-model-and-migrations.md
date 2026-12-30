# 数据库模型与迁移技术手册

> 本文描述 SQLite 存储结构、迁移运行器、索引与全文检索设计。字段与约束以迁移 `000`–`039` 全部应用后的干净库快照 `tests/schema_snapshot.json` 为准。
> `038` 随 PR #65 合入 `main`；`039` 随 PR #66（视觉多模态与副驾驶）合入。

## 一、迁移机制

### 1. 运行器与约定

- 注册表：`backend/migrations/__init__.py` 的 `MIGRATIONS`，每项是 `(version, 描述, 模块名, 入口函数名)`。
- 跟踪表：`schema_migrations (version TEXT PRIMARY KEY, applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)`。
- 入口：
  - CLI：`.venv/bin/python -m backend.migrations`（执行全部未应用项）与 `... status`（只看状态）；
  - Web 启动自动迁移：非 DEBUG 环境默认 `AUTO_MIGRATE=True`（见 `backend/bootstrap/security.py` 与 `backend/config.py`）。迁移是运维动作，模块内部会先设 `SKIP_SECRET_KEY_CHECK=1` 并加载 `.env`，避免因 `SECRET_KEY` 未设阻塞迁移。
- **失败语义**：`apply_migrations` 按列表顺序执行，某条抛异常后捕获、回滚该条并在 `schema_migrations` 中**不写入**该版本，`break` 停止后续迁移（防止后续迁移依赖未建好的表），CLI 非零退出。
- **幂等规范**（新增迁移必须遵守）：
  1. 提供无参幂等 `migrate()`；
  2. 用 `backend/migrations/_utils.py` 的 `with transaction() as conn:`（内部成功 commit、异常 rollback 再抛出）；
  3. 加列用 `backend/utils/sqlite_schema.py` 的 `add_columns_if_missing(conn, table, [(col, def), ...])`（先 `PRAGMA table_info` 不盲吞异常）；建表/索引用 `CREATE TABLE IF NOT EXISTS` / `CREATE INDEX IF NOT EXISTS`；改表前先 `table_exists`；
  4. 只向 `MIGRATIONS` **末尾追加**，不改已发布历史版本号。
- **测试快照同步**：修改表结构后运行 `.venv/bin/python scripts/generate_schema_snapshot.py` 更新 `tests/schema_snapshot.json`，`tests/migrations/test_schema_snapshot.py` 会与全新建库结果严格比对。`tests/conftest.py` 的 `schema_template` 是 session 级模板库（`init_db()` + `apply_migrations()`），每个测试复制一份成独立临时 SQLite 文件，绝不碰 `db/` 下的真实库。

### 2. 全部迁移清单（000–039）

| 版本 | 说明 |
|---|---|
| `000_baseline` | 基础 schema（新建空库时使用） |
| `001_multiauthor` | 用户表多作者字段 |
| `002_knowledge_base` | 知识库独立空间与树形分类 |
| `003_drafts` | 草稿同步表 |
| `004_image_optimization` | 图片优化记录表 |
| `005_ai_features` | AI 配置与历史表 |
| `006_access_control` | 文章访问控制字段 |
| `007_add_post_type` | 文章类型字段 |
| `008_ai_provider_cleanup` | AI 提供商清理与 ai_base_url 字段 |
| `009_embeddings` | 向量嵌入表与用户 Embedding 配置 |
| `010_site_settings` | 站点配置表（自定义站点图标等） |
| `011_content_format` | 存量文章 content_format 标注纠偏（检测真实格式） |
| `012_ai_catalog` | AI 提供商与模型目录表 |
| `013_p1_features` | 定时发布、软删除、修订历史与多草稿设备 |
| `014_draft_unique_index` | 修正 drafts 唯一索引以支持多设备草稿 |
| `015_background_tasks` | 持久化后台任务队列 |
| `016_drop_duplicate_index` | 移除冗余索引 idx_post_type |
| `017_optimized_image_paths` | 优化图路径规范化（绝对路径改相对路径并回填 feed_path） |
| `018_companion` | 个人成长伴侣设置、记忆、证据与单篇对话 |
| `019_companion_phase2` | 伴侣自由对话、历史引用、记忆事件与月度回顾（重建表允许 `post_id NULL` 自由对话，建两个部分唯一索引） |
| `020_companion_phase3` | 伴侣完整自我画像与决策卡片闭环 |
| `021_companion_understanding` | 伴侣证据观察、反证假设、正式纠正与来源过滤 |
| `022_companion_living_map` | 伴侣相处规则、误读笔记、回路例外、长期问题、盲评与主动回看 |
| `023_companion_voice` | 伴侣人设提示、思考强度档位与伴侣专用对话模型 |
| `024_companion_agent_memory` | 伴侣 Agentic 记忆、反思审计日志与气泡反馈 |
| `025_companion_memory_evolution` | 伴侣记忆自进化：playbook计数/时序替代/快照回滚/状态表 |
| `026_companion_user_profile` | 伴侣用户资料卡：称呼与关于我信息 |
| `027_companion_profile_sources` | 完整画像来源统计：资料卡与记忆数量 |
| `028_companion_legacy_cleanup` | 清理旧版候选记忆表、旧断言列与旧队列任务 |
| `029_user_ai_providers` | 用户多供应商 AI 配置（历史中间表） |
| `030_ai_provider_api_key` | 供应商目录增加加密 API 密钥字段（`ai_providers.api_key`） |
| `031_drop_user_ai_providers` | 移除冗余的用户多供应商密钥表，密钥统一挂在供应商上 |
| `032_remove_custom_provider` | 移除内置自定义 (OpenAI 兼容) 供应商种子 |
| `033_task_queue_priority` | 后台任务队列优先级列与索引（配合 running 租约回收） |
| `034_agent_platform` | 个人智能体平台：模型分层/推送配置、`agent_runs` 审计、提醒与定时幂等表 |
| `035_agent_journal_goals` | 个人智能体日常事件流 `journal_entries`（含 FTS）与目标 `goals` |
| `036_agent_search_fts` | 个人智能体统一 FTS5 检索索引与同步触发器（按 SQLite 能力自动选 trigram/unicode61/无 FTS5） |
| `037_fix_posts_fts_triggers` | 恢复 `posts_fts` 标准外部内容同步触发器并重建全文索引 |
| `038_agent_autonomy` | 智能体自主性：周期任务、周期重复提醒、发布确认令牌、多会话归档（删旧单自由对话唯一索引）与批注检索索引 |
| `039_agent_vision_copilot` | 伴侣看图开关 `vision_enabled`（`auto/on/off`）与编辑器副驾驶配套 |
| `040_unify_content_model` | 统一内容模型：文章/日常随记/知识库三类型，废弃卡片表并迁移旧日常速记 |
| `041_ai_model_temperature` | AI 模型固定温度 `ai_models.temperature`（`NULL` 跟随场景，数值强制固定；回填火山方舟 `kimi-k3.2-*` 为 1） |

---

## 二、核心表分组

迁移后干净库约 65 张表（含 FTS5 自动派生的影子表）。按业务分组如下：

### 1. 内容与笔记（`posts` 统一表）

`posts` 是博客、知识库、日常随记共用的主表。关键区分列：

| 列 | 取值与含义 |
|---|---|
| `post_type` | `'blog'`（博客空间，含笔记）或 `'knowledge'`（知识库文档，空间由 `categories.space` 与 `post_type` 区分） |
| `type` | `'post'`（正式文章）或 `'note'`（轻量笔记/日常随记）。日常随记统一为 `post_type='blog' AND type='note'` |
| `is_published` | 0=草稿/未发布，1=已发布 |
| `access_level` | `'public'`、`'login'`、`'password'`、`'private'` 四档 |
| `access_password` | 访问密码哈希（不存明文），`hash_access_password` 处理 |
| `content_format` | `'html'` 或 `'markdown'`（决定正文解析与清洗方式） |
| `category_id` / `author_id` | 分类与用户外键（`categories.space` 区分 `'blog'` 与 `'knowledge'`） |
| `publish_at` / `created_at` / `updated_at` | 定时发布时间 / 创建 / 更新时间。`created_at` 与 `updated_at` 均为 **naive UTC 字符串**（`YYYY-MM-DD HH:MM:SS`） |
| `deleted_at` | 软删除时间戳（回收站），查询条件普遍带 `deleted_at IS NULL` |
| `metadata` | JSON 文本，统一随记存 `{kind, mood, energy, raw_text, audio_path, source}` 等元数据 |

相关表：
- `tags`（`name UNIQUE`）+ `post_tags`（`post_id, tag_id` 联合主键）：博客、知识库与随记共用标签；分类按空间各自使用 `categories`（`parent_id`、`space`、`sort_order`）。
- `note_links`：`source_post_id, target_post_id`（`UNIQUE(source_post_id, target_post_id)`，双向各查一次），用于 `get_full_document` 返回 `linked_notes`。
- `post_revisions`：文章修订历史快照（含 `tags_json`），`create_post_revision` 每次保存/AI 修改前自动写并只保留最近 100 条。
- `drafts`：编辑器自动保存暂存快照表（内部防丢稿机制，表保留；仅存绑定已有 `post_id` 的未提交快照，不出现在任何草稿/内容列表中。业务「草稿」只是 `posts.is_published = 0` 的状态）。

### 2. 内容类型与已废弃表清理（迁移 040）

统一内容模型收敛为三种类型，全部存于 `posts` 表（`post_type` + `type` 组合锁定）：
- 正常文章：`post_type='blog' AND type='post'`（对外 `content_kind='article'`）。
- 日常随记：`post_type='blog' AND type='note'`，默认 `access_level='private'`（`content_kind='note'`）。早期 `journal_entries` 历史速记已由迁移 `040` 无损迁入 `posts(type='note')` 并删除旧表。
- 知识库文档（含浏览器扩展采集）：`post_type='knowledge' AND type='post'`（`content_kind='knowledge'`），来源网址存独立列 `posts.source_url`，标签走 `post_tags`。扩展采集默认进入知识库分类「资料卡片（外部收藏素材）」（固定 `slug='external-collections'` 定位，同 URL 合并追加）。

迁移 `040` 已物理删除 `cards` 与 `card_annotations` 表（卡片数据不保留，迁移前自动生成 SQLite 整库备份与卡片 JSON 冷备到数据库同级 `backups/` 目录），并清理死列 `posts.source_card_ids`、`posts.parent_note_id`（仅在 SQLite ≥ 3.35.0 物理 `DROP COLUMN`；更低版本如 Debian 11 的 3.34.1、Ubuntu 20.04 的 3.31.1 仅删除 `idx_parent_note` 索引并保留两个不再被任何代码读写的历史空列，避免重建 `posts` 主表风险）。

### 3. 伴侣与长期理解（`companion_*`）

| 表 | 关键列与作用 |
|---|---|
| `companion_settings` | `user_id` 主键；开关 `enabled`、`include_private`、`include_unpublished`、`proactive_enabled`；排除 `excluded_category_ids_json`、`excluded_tag_ids_json`；人设与模型 `persona_prompt`、`chat_thinking_level`、`chat_model`、`fast_model`、`reason_model`、`preferred_name`、`about_user`、`vision_enabled`；主动接话 `last_proactive_at`；简报推送与偏好列（034 添加：`asr_model`、`asr_base_url`、`notify_provider`、`notify_webhook_url`、`notify_telegram_chat_id`、`morning_briefing_enabled/time`、`evening_review_enabled/time`、`weekly_audit_enabled`） |
| `companion_conversations` | `id, user_id, post_id NULL, title, summary_text, summary_until_id, is_archived, created_at, updated_at`。**无内联 UNIQUE**；索引见下文第三节 |
| `companion_messages` | `id, conversation_id, role(user/assistant), content, sources_json, kind(message/milestone/proactive), meta_json, feedback(''/'up'/'down'), created_at`；`meta_json` 存 `tool_trace`、`tool_actions`、`memory_actions`、`images`、`injected_style_ids` 等轻量 JSON |
| `companion_user_assertions` | 正式用户断言与纠正（`content`、`kind`、`source`、`prompt_suppressed`、`active` 等） |
| `companion_hypotheses` + `companion_hypothesis_evidence` + `companion_observations` | 模式假设（`statement`、`scope_condition`、`status`、`horizon`、`basis_kind`、`confidence_level`、`independent_days`）、证据连接（`polarity` 支持/反例/独特结果、`quote`、`post_id`）、原始观察片段 |
| `companion_profile` + `companion_profile_versions` | 当前完整画像正文与最多 20 个历史版本 |
| `companion_decisions` | 决策卡片（情境、选择、理由、预期、把握度、证伪信号、结果回看等） |
| `companion_agent_memories` | Agentic 记忆（列见下方第四节详述） |
| `companion_agent_memory_logs` | 记忆变更审计日志（记录修改前后、批次 ID 供整批回滚） |
| `companion_memory_state` | 记忆子系统键值状态（如 Core 画像缓存、`last_dream_at`） |
| `companion_interaction_rules` / `companion_misreads` | 相处规则（明确规则立即生效 vs 候选规则待确认）与 AI 误读自检笔记 |
| `companion_inquiry_threads` / `companion_nudge_topics` / `companion_excluded_posts` | 长期/开放问题话题（注意：**这张表叫 `inquiry_threads`**，和对话表 `companion_conversations` 不是一回事）、主动提及话题冷却反馈、被排除出长期理解的来源记录 |

### 4. Agentic 记忆详细字段（`companion_agent_memories`）

```sql
id, user_id, category DEFAULT 'fact', content, keywords DEFAULT '',
salience DEFAULT 5, pinned DEFAULT 0, status DEFAULT 'active', superseded_by,
source DEFAULT 'chat_auto', conversation_id, evidence_quote DEFAULT '',
example_user DEFAULT '', example_reply DEFAULT '', embedding BLOB, embedding_model DEFAULT '',
hit_count DEFAULT 0, last_used_at, last_confirmed_at, created_at, updated_at,
condition DEFAULT '', helpful DEFAULT 0, harmful DEFAULT 0, related_ids DEFAULT '[]'
```

- `status='superseded'` + `superseded_by`：旧事实被新事实替代后保留历史链，查询默认只取 `active`（需要历史时才带 `include_history`）。
- `example_user` + `example_reply` 非空：用户点赞沉淀的动态 few-shot 语感示例（与抽象 style 经验区分；离线经验合并逻辑会避开带示例的行）。

### 5. 智能体平台与自动化表（`agent_*` 与 `goals`）

- `agent_runs`：运行审计。字段：`id, user_id, trace_id, run_type, model, provider, input_tokens, output_tokens, cached_tokens, reasoning_tokens, cost, currency, latency_ms, status, error, tool_calls_json, meta_json, created_at`。
- `agent_reminders`：`id, user_id, content, remind_at, status('pending'/'sending'/'sent'/'done'/'cancelled'), source, created_at, updated_at, sent_at` + 038 追加 `repeat_type('none/daily/weekly'), repeat_weekdays(JSON int 数组), last_sent_at`。索引 `idx_agent_reminders_user_status_time(user_id, status, remind_at)`。
- `agent_schedule_runs`：`UNIQUE(user_id, schedule_type, run_key)` + `status('queued'/'done'/'failed')`、`detail`（截 500 字）、时间戳。所有调度动作先 `INSERT OR IGNORE` 拿触发权。
- `agent_scheduled_tasks`（038 新表）：自定义自然语言周期任务。字段：`id, user_id, title, prompt, repeat_type('daily'/'weekly'), time_of_day('HH:MM' 本地), weekdays_json, push_enabled, enabled, last_run_at, created_at, updated_at`，外键 `user_id REFERENCES users(id) ON DELETE CASCADE`，索引 `(user_id, enabled)`。
- `agent_confirmations`（038 新表）：敏感动作一次性令牌。字段：`id, user_id, action, target_id, token, status('pending'/'consumed'/'cancelled'), expires_at, created_at, consumed_at`，约束 `UNIQUE(user_id, token)`，索引 `(user_id, status)`。
- `goals`：`id, user_id, title, horizon('year/quarter/month'), status('proposed/active/paused/done/dropped'), metric, target_value, current_value, start_at, end_at, notes_json, created_at, updated_at`。
- `journal_entries`（035 旧速记流，仍保留）：`id, user_id, entry_date, recorded_at, kind, raw_text, clean_text, mood, energy, tags_json, source, audio_path, duration_sec, visibility, transcript_status, ...`；新的统一随记写 `posts`，这里只用于历史数据合并读取。

### 6. 队列、认证与 AI 目录表

- `background_tasks`：`id, kind, dedupe_key, payload, status('pending'/'running'/'done'/'failed'), attempts, max_attempts, run_after, locked_at, locked_by, last_error, created_at, updated_at`（033 加 `priority`），详见 [任务队列与调度器](task-queue-and-scheduler.md)。
- `ai_providers` / `ai_models`：模型目录；`ai_providers.api_key` 存加密后的密钥。`ai_models.temperature`（迁移 `041`）为模型级固定温度：`NULL` 表示各功能按场景使用默认温度（如摘要 0.5、续写 0.8），填写 0~2 的数值则强制该模型所有调用使用此温度（适用于火山方舟部分 Kimi 等仅允许 `temperature=1` 的模型）；运行时若服务商仍返回 temperature 限制错误，也会自动改用 1 重试并记住。`users` 上的 `ai_api_key`/`ai_model` 等为用户当前选择的模型配置。
- `api_keys`：`id, user_id, api_key TEXT UNIQUE, is_active, created_at`（扩展与 API Key 认证用；注意此列存 Key 原文而非哈希，`validate_api_key` 校验 `is_active` 与用户状态）。

---

## 三、关键索引与约束设计（易踩坑点）

### 1. 会话部分唯一索引（迁移 `038` 调整）

迁移 `019` 曾创建两个部分唯一索引：
- `idx_companion_conversation_post ON companion_conversations(user_id, post_id) WHERE post_id IS NOT NULL`：**保留不变**，保证单篇记录对话一人一记录一个，且让 `INSERT ... ON CONFLICT DO NOTHING` 有效。
- 原 `idx_companion_conversation_general ON companion_conversations(user_id) WHERE post_id IS NULL`：**在 `038` 中 `DROP INDEX IF EXISTS` 删除**，否则一个用户建第二个自由话题会报 `UNIQUE constraint failed: companion_conversations.user_id`。
- 替代普通非唯一索引：`idx_companion_conversations_general ON companion_conversations(user_id, post_id, is_archived)`，查询按 `updated_at DESC, id DESC` 取最新活跃话题。

### 2. 后台任务部分唯一去重索引

```sql
CREATE UNIQUE INDEX idx_background_tasks_dedupe
ON background_tasks(kind, dedupe_key)
WHERE dedupe_key IS NOT NULL AND status IN ('pending', 'running');
```

含义：只有「正在排队或正在执行」的任务互斥；任务一旦 `done`/`failed`，旧行保留在表里也不阻止下一期（例如第二天同一个 `agent-reminder:<id>`）再次入队。领取索引为 `idx_background_tasks_claim(status, priority DESC, run_after, id)`。

---

## 四、全文索引（FTS5）与 rowid 偏移约定

系统里有两个独立的 FTS 体系，用途不同：

1. **`posts_fts`**（外部内容表 `content='posts'`）：服务博客传统全文搜索与模型层 `search_posts`。迁移 `037` 恢复 `posts_ai / posts_ad / posts_au` 标准外部内容触发器。注意外部内容 FTS5 **不支持普通 `DELETE FROM posts_fts WHERE rowid=?`**（会触发 `malformed`），删除必须走特殊 `INSERT INTO posts_fts(posts_fts, rowid, ...) VALUES('delete', ...)` 指令（由触发器代劳）或 `rebuild` 命令。
2. **`agent_search_fts`**（普通独立 FTS5 表 `fts5(title, body, tokenize=...)`）：服务智能体统一检索 `search_records`。分词器由迁移 `036` 探测（`trigram` → `unicode61` → 不建表）。

`agent_search_fts` 的 **rowid 偏移分配**（因为不同表的主键 ID 会重叠，必须编码进一个整数 rowid）：

| 来源表 | rowid 公式 | 反解类型（`_rowid_to_ref`） |
|---|---|---|
| `posts`（文章/日常随记/知识库文档） | `id`（0 起） | `('post', id)` |

- **触发器命名**：`trg_agent_fts_<table>_<insert|update|delete>`。
- **触发器与偏移清理**：迁移 `040` 删除了 `journal_entries`、`cards`、`card_annotations` 对应的全部触发器并清除 `rowid >= 100_000_000` 的历史索引行，此后 `agent_search_fts` 只索引 `posts` 表。若手工重跑 `036.migrate()`，其按 `table_exists` 判断的逻辑也只会为仍存在的 `posts` 表建 3 个触发器。
- **检索时的分词器缓存**：`search.py` 的 `_FTS_MODE_CACHE` 缓存 `trigram`/`unicode61`/`none` 30 秒；若 `agent_search_fts` 表不存在则返回 `none` 直接跳过 FTS 查询。
