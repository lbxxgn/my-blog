# 个人智能体与伴侣技术架构（AI Agent Architecture）

> 本文描述当前个人智能体与伴侣的完整实现架构（覆盖 PR #59/#63/#65 与 PR #66，对应迁移 `018`–`039`）。
> 相关阅读：[总体架构](overview.md)、[数据模型与迁移](data-model-and-migrations.md)、[任务队列与调度器](task-queue-and-scheduler.md)、[评测手册](../development/evaluation.md)。

## 一、总体定位与分层

系统的「伴侣」与「个人智能体」共用一套大脑，外层有四种交互界面，内层收敛到一套上下文组装、模型路由、工具执行器与审计：

```
┌─────────────────────────────────────────────────────────────────────┐
│ 入口层                                                               │
│  /companion 全屏对话   首页/文章内嵌小窗   /agent 随记与设置页         │
│  博客 Quill AI 面板    知识库 AiPanel.tsx   外部 MCP 客户端 / REST API │
└───────────────┬──────────────────────────────┬──────────────────────┘
                │ SSE / JSON                   │ JSON / stdio MCP
                ▼                              ▼
┌─────────────────────────────────────┐  ┌────────────────────────────┐
│ 对话引擎 (companion_understanding)   │  │ 编辑器副驾驶 & MCP         │
│ deep_chat.run_deep_chat             │  │ copilot.run_editor_copilot │
│  - 多会话归属/自动标题/摘要压缩      │  │ scripts/mcp_server.py      │
│  - 上下文 sections 组装              │  └──────────┬─────────────────┘
└───────────────┬─────────────────────┘             │
                │                                   │
                ▼                                   ▼
┌─────────────────────────────────────────────────────────────────────┐
│ 模型与工具运行时                                                     │
│  - 模型分层 models.py (fast / chat / reason，目标模型 + 供应商解析)   │
│  - chat.py 工具循环 _run_tool_chat_loop（非流式 + 工具后真流式收尾）  │
│  - 多模态注入 vision.py（image blocks 注入与降级剥离）               │
│  - 统一工具执行器 tools.py execute_agent_tool（OpenAI spec + 权限）  │
└───────────────┬──────────────────────────────────┬──────────────────┘
                ▼                                  ▼
┌──────────────────────────────┐  ┌────────────────────────────────────┐
│ 检索与笔记网关 (search/notes) │  │ 记忆与长期理解子系统               │
│ 混合检索 RRF / 时间线 / 全文  │  │ agentic memory + 反思 + Dreaming   │
└──────────────────────────────┘  └────────────────────────────────────┘
                │                                  │
                └────────────────┬─────────────────┘
                                 ▼
┌─────────────────────────────────────────────────────────────────────┐
│ SQLite 数据层：posts(统一 blog/note/knowledge)、companion_*、agent_*、 │
│ goals、journal_entries(历史)、background_tasks、agent_schedule_runs    │
└─────────────────────────────────────────────────────────────────────┘
```

核心目录：

- `backend/services/agent/`：平台层（工具、检索、笔记统一、周期任务/简报、调度器、模型路由、多模态、副驾驶、评测、画像快照）。
- `backend/services/companion/understanding/` 与 `backend/services/companion/llm/understanding/`：深度理解与对话引擎（证据检索、上下文 sections、模型提示与工具循环、观察/假设流水线）。
- `backend/services/companion/memory/`：Agentic 记忆（工具、召回、显式记忆命令、反思整理、反馈学习、梦境大整理）。
- `backend/services/companion/living/`：相处规则、误读笔记、长期问题与低频主动接话。

---

## 二、对话主链路 `run_deep_chat`

文件：`backend/services/companion/understanding/deep_chat.py`（服务入口在 `backend/services/companion/conversation.py` 的 `chat_general` / `chat_about_post`）。

### 1. 输入与前置守卫

1. 读取 `companion_settings`，若 `enabled=False` 抛 `UnderstandingScopeError('请先在伴侣设置中开启功能')`（路由捕获后返回 400 明确提示）。
2. 处理 `images` 参数：仅接受 `/static/uploads/` 相对地址或 `http(s)://` 地址，去重后最多 6 个。若用户只发图没打字，补一句默认引导语。
3. **多会话归属校验**：
   - 传入 `conversation_id` 时，先调 `get_companion_conversation(user_id, conversation_id)` 验证属于本人且与 `post_id` 类型匹配（自由话题 vs 单篇记录话题），不匹配抛 `ValueError` 返回 400，**绝不创建影子话题或越权读写**。
   - 未传 `conversation_id` 时：单篇对话走 `get_or_create_conversation(user_id, post_id, ...)`（靠部分唯一索引 `idx_companion_conversation_post` 保证一人一记录一个会话）；自由对话走 `get_or_create_general_conversation`（取 `post_id IS NULL AND is_archived=0` 中 `updated_at DESC, id DESC` 最新活跃话题，没有则新建）。
4. 用户消息解析称呼（`save_preferred_name_from_message`）、纠正正则（`CORRECTION_RE`）：若命中「你理解错了 / 其实不是…」等，立即写入正式用户断言（`add_companion_user_assertion`，`kind='correction'`），并触发误读笔记与画像流水线标记，但纠正本身在当轮即生效。

### 2. 上下文组装 `build_deep_chat_sections`

输出一个 `sections` dict，包含：

- **基础与分层背景**：
  - `<current_local_time>`（UTC+8 本地时间，供相对时间换算）；
  - `<interaction_rules>`（相处规则）、`<agenda_hint>`（`detect_agenda` 议程识别结果）与 `<response_guide>`；
  - `<user_assertions>`（正式断言与否定旧说法，优先级最高）；
  - `<agent_memories>`（`build_agent_memory_context` 注入相关长期记忆与风格经验，记录 `injected_style_ids`、`injected_memory_ids` 供事后归因）；
  - `<hypotheses>`（精简后的假设置信与反例边界）、`<ai_misread_self_check>`（若当前话题命中历史误读笔记）；
  - `<profile_snapshot>`（`services/agent/context.py` `get_profile_snapshot` 拼装的确定性事实摘要）与 `<about_user>`（用户资料卡，放 system prompt 区）；
  - `<related_evidence>`（`retrieve_evidence_candidates` 用跨概念扩展查询检索出的作者原文片段，深聊模式才用 LLM 二次精排以控制延迟）。
- **风格与历史**：点赞示例 `<liked_reply_examples>`、`user_own_words`、压缩后的历史脉络摘要 `<earlier_conversation_summary>`，以及最近 10 条真实角色历史 `history_turns`（`_merge_chat_turns` 合并连续同角色消息并截断过长旧文）。

### 3. 闲聊判定与确定性预检索（重要防漏机制）

- **修正后的 `casual_turn`**：只有 `mode='chat'`、`agenda_key='open'`、长度 ≤22 字且**不含个人线索**（`personal_lookup_cue` 为假）才算闲聊。短事实问题如「我昨天记了什么？」「果果是谁？」不再被误判为闲聊。
- **确定性预检索 `_pre_retrieve_personal_context`**（在模型回答前由代码直接执行，不依赖模型自觉调工具）：
  - 相对/明确日期解析 `resolve_relative_date_range`：支持大前天/前天/昨天/昨晚/今天/本周/上周/最近 7 天、`YYYY-MM-DD`、中文 `YYYY年M月D日`、`M月D日`（当年日期若晚于今天+2天则归上一年，区间最长截到 31 天）→ 调 `get_timeline` 取最多 15 条组成 `<timeline_context>`。
  - 个人/知识库检索线索（`_PERSONAL_LOOKUP_RE` 或 `personal_evidence_requested`）→ 调 `search_records`（含 `blog/knowledge/journal/card/annotation`）取前 5 条组成 `<auto_retrieved_sources>`。
  - **隐私过滤边界**：预检索写入 prompt 前，所有 `posts` 来源的条目必须通过 `companion_allowed_post_ids` 过滤（`include_private`、`include_unpublished`、`companion_excluded_posts`、noise 观察状态、排除分类/标签、`author_id=user_id`），被过滤的条目正文绝不拼进背景字符串。来源记录 ID 仅在属于 `posts` 表时并入 `context_post_ids` / `allowed_post_ids` / `sources_by_post`（避免与 `journal_entries` 或批注 ID 撞号造成假引用）。

### 4. 模型请求与输出解析

- `_prepare_deep_chat_request` 构造：
  - `system`：人设（`persona_prompt` 或默认朋友人设）+ `_COMPANION_STYLE_GUIDE` + 用户资料卡 + `<profile_snapshot>`；
  - `history_turns`：真实多轮消息（不是把历史拼成一大段 prompt）；
  - 最后一条 `user`：`<context_for_this_turn>` 动态上下文 + 本轮原话。若本轮有 `vision_turn_blocks`（多模态附图），这条 `user` 的 `content` 变为 `[{'type':'text',...}, {'type':'image_url',...}, ...]` 列表。
- **工具子集**：`tool_specs_for_turn(user_id, message, mode, include_vision)` 给出精简工具列表（核心约 10 个常驻，按提醒/目标/整理发布关键词动态扩展）。
- **输出协议**：模型默认直接输出自然语言正文，可在最后一行附隐藏标记 `[[sources:记录ID,...]]`。`_chat_payload_from_raw` 剥离标记并只保留落在 `allowed_post_ids` 白名单里的 ID，映射为 `sources_by_post` 中对应的标题与 URL；模型没声明引用时 `sources` 为空，不伪造引用。

---

## 三、工具循环、SSE 与真流式收尾

文件：`backend/services/companion/llm/understanding/chat.py`。

### 1. SSE 接口协议

接口 `POST /api/companion/chat/stream`（`backend/routes/companion/chat.py`）：后台线程跑 `chat_general`/`chat_about_post`（传 `on_event`），事件放进 `queue.Queue`，主响应通过 `stream_with_context` 输出 `data: {json}\n\n`（25 秒无事件发 `: keepalive` 注释行保活）。

事件类型：

| `type` | 字段 | 含义 |
|---|---|---|
| `status` | `text` | 当前阶段或工具进行状态（如「正在搜索你的文章、随记、知识库和批注…」） |
| `tool_step` | `name`, `text`, `ok` | 单个工具执行完的人类可读摘要（前端状态栏显示 `✓ ...`） |
| `delta` | `text` | 正文增量 token（已经过 `_stream_visible_text` 过滤，不会把半截 `[[sources:` 标记推给用户） |
| `done` | `result` | 完整结果（与同步 JSON 一致：`answer`、`messages`（含持久化后的 `meta`）、`sources`、`tool_actions`、`memory_actions` 等） |
| `error` | `error` | 可展示错误；前端收到带 `noFallback` 标记后不再用非流式重发，防止重复写消息/重复执行写工具 |

### 2. `_run_tool_chat_loop`

- 工具决策轮次使用**非流式** `provider.chat_messages(call_msgs, tools=tool_specs)`（因为现有 `chat_messages_stream` 客户端只产出文本 delta 与 usage，不解析流式 tool_calls 分片，这样设计保证工具调用参数完整可靠）。
- 每轮最多执行 4 个工具调用，默认最多 `max_rounds=3` 轮工具决策（超预算强制走无工具纯文本收尾）。相同 `(name, args_str)` 在一轮对话里自动去重。
- **每工具执行前后发事件**：执行前 `on_event(status: 工具友好标签)`，执行后算 `_tool_trace_summary` 写进 `tool_audit` 并发 `tool_step` 事件。
- **工具后真流式收尾**：执行过工具后的下一轮，若 `on_delta` 存在且 provider 支持 `chat_messages_stream`，直接调用 `_stream_answer_from_messages` 做 `tools=None` 的流式收尾（一次流式调用即拿到最终文本，不再额外调一次非流式模型再分块假装流式）。流式失败/返回空时才回退非流式 `chat_messages` 并补齐剩余文本。
- **图片块注入**：执行 `look_at_images` 工具时，执行器把图片块追加到共享闭包列表 `pending_image_blocks`（通过 `image_sink` 传入 `execute_agent_tool`）。工具循环在 `call_msgs.extend(tool_messages)` 之后把图片块以一条新的 `user` 多模态消息附到 `call_msgs`，供下一轮模型直接看图（OpenAI 合法序列：`assistant(tool_calls)` → `tool...` → `user(multimodal)`）。**`tool_actions` / `tool_audit` 只存计数、标题与 URL，不存 base64**。
- **图片被拒降级**：循环内模型调用包在 `while True` 里，若异常符合 `looks_like_vision_rejection` 且 `messages_have_images(call_msgs)` 为真，调 `strip_images_from_messages` 去掉历史图片块、清空 `pending_image_blocks`、标记 `sections['_vision_disabled_runtime']=True` 后原地重试本轮（重试后不再含图片，第二次报错走正常错误分支，不会死循环）。

---

## 四、工具层与写操作安全分级

文件：`backend/services/agent/tools.py`（`TOOL_REGISTRY` 注册所有工具，统一入口 `execute_agent_tool` 返回 `(json_str, record)`）。

工具按 `group` 分组：
- `memory`（`TOOL_GROUP_MEMORY`）：`recall_memory`、`save_memory`、`update_memory`、`forget_memory`（来自 `companion_memory/tools.py` 的 `MEMORY_TOOL_SPECS`）。
- `read`：`search_records`、`get_timeline`、`get_full_document`、`look_at_images`、`list_tags`、`list_categories`、`fetch_url`、`list_goals`、`list_reminders`。
- `write`：`create_journal`、`update_document`、`organize_document`、`update_goal_progress`、`schedule_reminder`。
- `propose`：`propose_goal`、`create_draft`、`prepare_publish`。

安全规则：
1. `execute_agent_tool` 同时校验 `allowed_groups` 与 `allowed_tool_names` 白名单；所有分支返回 JSON 都有 `ok` 字段表达成败，异常统一捕获转为 `{'ok': False, 'error': ...}`，不让单个工具异常炸掉整个对话循环。
2. `_record` 键在 `_execute_read_or_write` 内部剥离后作为第二个返回值 `record` 传出，不会混进给模型看的 JSON 文本里。
3. 工具循环返回的 `payload['tool_actions']` 包含非记忆动作记录（`journal`、`draft`、`reminder`、`propose_goal`、`goal_progress`、`update_doc`、`organize`、`confirm_publish`），持久化到 assistant 消息 `meta.tool_actions` 供前端渲染卡片；记忆 `save/update/forget` 另存 `meta.memory_actions`（卡片渲染器会跳过这三个，避免重复展示）。
4. **发布安全**：`prepare_publish` 只写一行 `agent_confirmations`（`secrets.token_urlsafe(24)` 随机令牌，`expires_at` 30 分钟，`UNIQUE(user_id, token)`）并返回 `_record` `action='confirm_publish'`。真正发布在路由 `POST /api/agent/confirmations/<token>/execute`：先 `consume_agent_confirmation` 执行 `UPDATE ... SET status='consumed' WHERE status='pending' AND expires_at > now` 检查 `rowcount==1` 原子消费，再校验 `post.author_id == session['user_id']` 后更新 `is_published=1`、`access_level='public'`。模型对话与 MCP 进程里都没有可执行该发布的工具。

---

## 五、混合检索与统一笔记体系

### 1. `posts` 统一承载多种内容（`notes.py`）

- 早期有博客文章 `posts`、独立 `journal_entries`、知识库文档三套，用户找不到东西。现在日常随记统一写 `posts`（`post_type='blog'`、`type='note'`、`access_level='private'` 默认），标签走标准 `post_tags`/`tags`，元数据（`kind`、`mood`、`energy`、`raw_text`、`audio_path`、`source`）存 `posts.metadata` JSON。
- `list_unified_notes` 合并 `posts(type='note')` 与历史 `journal_entries`，返回统一字段 `origin`（`'post'`/`'journal'`）、`entry_key`、`clean_text`、`entry_date`、`url`、`has_audio` 等。

### 2. 检索网关（`search.py`）

- **候选召回三路融合**：
  1. **FTS5 BM25**：`agent_search_fts` 虚拟表（迁移 `036` 自动按能力选 `trigram`/`unicode61`/跳过），查询词做滑窗 3 字词或拉丁词 `OR` 查询，按 `bm25()` 排名取前 80 候选；
  2. **词法 `LIKE` 召回**：`_query_terms` 抽中文滑窗 bigram（过滤常见停用词如「我们/什么/这个」）与拉丁词，在 `posts`（标题/正文，统一承载文章 `type=post`、日常随记 `type=note` 与知识库文档 `post_type=knowledge`）中按 `post_type` 空间与 `author_id` 预筛（公开匿名场景 `user_id=None` 时不做 owner 限制，回表再按公开可见性过滤）；
  3. **向量召回 `_vector_search_refs`**：仅在用户配置了 Embedding 且有 Key 时调 `embed_text` + `search_similar`，不配置时直接返回空列表（零网络调用）。
- **融合排序**：词法覆盖度（前 10 词命中比例）+ FTS 名次加成 + 标签匹配加成算 `kw_ranked`，与向量名次一起做 **RRF**（`1/(60+rank+1)`）合并。
- **权限回表（`_hydrate_refs`）**：FTS/LIKE 只负责找候选 ID，**权限永远在回表 SQL + `post_listing_visibility` + `_doc_allowed` 重查一遍**，支持 `companion_scope`（伴侣自动画像范围）或 `include_private_notes`（本人范围+排除表）、`published_only`、`exclude_notes`、`own_only`、`tag` 过滤。密码/受限文章 `access_limited=True`，`snippet` 为空，摘要绝不外泄。
- `search_page` 复用 `_search_ranked` 提供 `(items, total)` 分页给 `/search` 网页和 `/api/search/all` 的 `unified_search` 使用，保证博客搜索页、命令面板和智能体网关同源。

---

## 六、多模态视觉子系统（`vision.py`）

- **能力判定**：`vision_enabled_for_user(user_id, settings, model_name)` 结合 `vision_enabled`（`auto/on/off`）与 `model_supports_vision` 正则（排除嵌入/语音/重排/纯文本模型）。
- **本地图片处理**：只接受 `/static/uploads/` 前缀（`unquote` 解码后校验真实路径在 `static/uploads` 目录树内，防 `..` 与 `%2F` 穿越）。用 Pillow 解码验证（格式白名单 JPEG/PNG/WEBP/GIF/BMP）、EXIF 转正、透明通道铺白底，`thumbnail(1280)` 后按质量 85/72/68 压缩至原始字节 ≤850KB，转 `data:image/jpeg;base64,...` 发给模型。
- **远程图片**：`http(s)://` 直接作为 `image_url.url` 传给模型提供方拉取，服务端不下载（无 SSRF）。
- **权限取图**：`get_post_images_for_viewer` 直接回查 `posts` 并走 `_doc_allowed` 与 `post_listing_visibility == 'full'`，所以 `look_at_images` 工具看不到别人私密记录里的图片。
- **上传接口**：`POST /api/companion/upload-image` 保存到 `static/uploads/companion/<user_id>/<uuid>.jpg`，先 `verify()` 再重新打开处理，限制 ≤15MB、≤40MP，原子替换临时文件并在 `finally` 清理临时文件。

---

## 七、记忆与长期理解子系统

### 1. 分层记忆结构

| 层 | 存储表 | 特点 |
|---|---|---|
| 用户资料与明确断言 | `companion_settings`（`preferred_name`、`about_user`）、`companion_user_assertions` | 用户亲口说的优先级最高；否定旧说法写 `prompt_suppressed` 防止重述 |
| 完整自我画像 | `companion_profile`、`companion_profile_versions` | 给人读的文章，不直接进 system prompt 当标签背；`is_stale` 标记新线索待更新 |
| Agentic 长期记忆 | `companion_agent_memories`、`companion_agent_memory_logs`、`companion_memory_state` | 分类 `fact/preference/event/pattern/style` 等，`salience` 重要度、`pinned` 置顶、`status`（`active/superseded/archived`）、`superseded_by` 时序替代链、可选向量 BLOB、`condition/helpful/harmful` ACE 字段、`example_user/example_reply` 点赞语感示例 |
| 证据观察与假设 | `companion_observations`、`companion_hypotheses`、`companion_hypothesis_evidence` | 支持/反例/独特结果（exception）证据，`unique result` 不压置信度；用户确认的条目不静默退休 |
| 相处与自省层 | `companion_interaction_rules`、`companion_misreads`、`companion_inquiry_threads`（开放/长期问题）、`companion_nudge_topics` | 当句指令 > 生效相处规则 > 下拉模式；长期问题可约续聊日期 |

### 2. 聊天显式命令、反思与墓碑

- 聊天开始前先跑 `handle_explicit_memory_command`：命中明确「记住 X / 忘掉 Y」直接在代码里增删，不进 LLM 判断；把结果写进 `<memory_action_result>` 告诉模型已完成，严禁模型再调 `save_memory` 重复写。
- 每轮结束后 `schedule_memory_reflection` 投递 `companion_memory_reflect` 后台任务（`priority=10` 高优先级），把本轮对话与本轮已执行的写工具记录（`prior_tool_actions`）传给反思器去重，决定提取/更新哪些记忆。
- **墓碑机制**：`forget_memory` 不仅改状态，还把规范指纹记入防复活清单；`save_memory` 保存前查墓碑，命中直接返回 `ok=False`（离线评测 `tool-forget-and-tombstone` 专门验证这一条）。
- **Dreaming 整理**：`companion_dream` 后台整理批次前生成状态快照，日志可整批回滚（`/api/companion/agent-memories/logs/<id>/rollback`）。

---

## 八、编辑器 Agent 副驾驶（`copilot.py`）

- **统一入口**：`POST /api/agent/copilot` → `run_editor_copilot`。
- **上下文**：前端传当前未保存的 `title`、`content`（博客 HTML / 知识库 Markdown）、`selection_text`、`categories`、`tags`、`category_id`、`post_id` 与最近 `history`（服务端只保留 `user/assistant` 角色，拒绝伪造 system/tool 消息注入）。系统提示词里塞 `<editor_context>`、`<available_categories>`、`<selected_text>`、`<draft_content>`（截断 16000 字提示）以及 `build_editor_ai_context`（同一份画像快照 + 3 条相关旧文素材）。
- **工具集**：复用 `COPILOT_READ_TOOL_NAMES` 的读/记忆检索工具（经 `execute_agent_tool` 并带 `allowed_tool_names` 白名单执行），加本地处理的 3 个工具：
  - `propose_draft_metadata`：把标题/摘要/标签（≤8 个、去 `#` 去重）/分类（必须匹配传入分类列表里的 ID）/类型写入内存 `meta_box`；
  - `propose_draft_edit`：把 `mode` 和 `content` 格式化并清洗（博客用 `render_html`/`render_markdown` bleach 白名单，纯文本无标签时用 `build_note_html` 包 `<p>`；知识库保留 Markdown）写入 `edit_box`；
  - `look_at_images`：支持 `source_type='draft'` 用前端传上来的草稿图片 URL 列表（未入库的新图也能看），或按 `source_type='blog'/'knowledge'/'note'` + `id` 查已存记录图片。
- **绝不写库改稿**：`copilot.py` 只读 DB 和写审计表（`agent_runs` 的 `run_type='editor_copilot'` + 尽力写 `ai_tag_history`），不改 `posts` 正文；应用发生在客户端编辑器里，可撤销。
- **兜底提案**：对于 `summary`/`continue`/`restructure`/`polish` 预设或含明确写作/改写意图的 `chat` 自由指令，若模型只输出了文本没调 `propose_draft_edit`，自动把回复正文包装成可应用的 `edit_proposal` 返回，保证前端永远能给出「一键应用」按钮。

---

## 九、审计、成本与缓存友好设计

- 所有伴侣对话轮次和智能体运行都写 `agent_runs`：`trace_id`、`run_type`、`model`、`provider`、各类 token（input/output/cached/reasoning）、`cost`、`currency`、`latency_ms`、`status`、`error`、`tool_calls_json`（只存 `{name, arguments前300字, ok, summary}`，不含图片二进制）、`meta_json`。
- `_prepare_deep_chat_request` 把**稳定不变的人设/画像快照放在 system**，把**每轮变化的证据/时间/工具提示放在最后一条 user 的 `<context_for_this_turn>` 里**，最大化前缀缓存命中（`cached_tokens` 会在 usage 中统计）。
- 反思、纠正画像更新等重活放后台队列异步跑（`companion_memory_reflect`、`companion_profile`），SSE 路径用独立线程+队列转发，前端断开轮询不影响消息已落库（消息在生成成功后一次性持久化 user+assistant 两条记录）。
