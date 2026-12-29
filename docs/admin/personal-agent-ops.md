# 个人智能体与伴侣运维手册

本篇写给**站点管理员 / 部署者**：讲怎么把个人智能体（伴侣对话、记忆、定时简报、周期提醒、自定义周期任务、多模态看图、语音转写、MCP 与评测）配置好、保证后台调度可靠运行、看懂日志和排查常见报错。

面向普通用户的功能怎么用请看 [伴侣使用手册](../user-guide/companion-and-agent.md) 与 [自动化手册](../user-guide/automation-briefings-goals.md)；想看内部实现原理请看 [智能体技术架构](../architecture/ai-agent-architecture.md)。

---

## 一、三层配置入口，别再找错地方

系统以前设置比较散，现在按职责分成了三层（后台旧面板都保留兼容，常用设置已集中到 `/agent`）：

| 配置页 | 地址 | 管什么 |
|---|---|---|
| **AI 设置** | `/admin/ai/configure` | **API 密钥与开关的主场**：选择当前供应商和模型、填 API Key（加密存数据库 `ai_providers.api_key`，**不在 `.env` 里**）、开启 AI 功能；Embedding 服务配置与向量索引重建 |
| **AI 供应商与模型目录** | `/admin/ai/catalog` | 管理内置（阿里百炼 `dashscope`、DeepSeek）和自定义 OpenAI 兼容供应商的 Base URL、可用模型列表、定价与默认模型；一个供应商只存一份密钥，可按模型切换 |
| **智能体设置（日常常用）** | `/agent` →「智能体设置」 | **人设话术、称呼/关于我、对话专用模型、看图能力开关、主动接话开关**；自定义周期任务；早/晚简报与周审计开关时间；Server酱/Telegram/Webhook 推送；快/推理/ASR 模型分层；运行审计与手动跑简报/测试推送 |
| **伴侣高级设置** | `/admin/companion` | 开启伴侣总开关 `enabled`、阅读范围（`include_private` / `include_unpublished`、排除分类标签）、完整画像与记忆审计回滚、正式断言、AI 误读笔记、相处规则、深度回填 |

> 顶部导航也有「日常速记」直达 `/agent`。`POST /api/companion/settings` 支持**部分字段更新**（没传的开关自动沿用当前值，不会误关）。

---

## 二、模型分层与看图开关

### 1. 三档模型角色（`services/agent/models.py`）

系统不会把所有事都丢给最贵的大模型，而是分三档解析（显式传 `provider` 时优先，否则按下面顺序）：

| 角色 | 配置字段（存 `companion_settings`） | 干什么用 | 未填时回退到 |
|---|---|---|---|
| **fast（快模型）** | `fast_model` | 语音转写轻整理、记忆反思抽取、摘要/重排、`--live` 拒答 judge 等轻任务 | 用户在 AI 设置里的默认 `ai_model` |
| **chat（对话模型）** | `chat_model` | 伴侣日常对话、编辑器副驾驶、自定义周期任务主循环 | 用户在 AI 设置里的默认 `ai_model` |
| **reason（深推理模型）** | `reason_model` | 周度成长审计、记忆反馈重写与经验提炼、深度理解任务 | `chat_model`（若配了）→ 默认 `ai_model` |

- 模型名指向哪个供应商，由 `services.companion.llm.resolve_provider_for_model(user_id, model)` 根据模型目录与密钥自动匹配；匹配不到时回退用户当前 AI 供应商。
- 配置对话专用模型只影响伴侣，不影响后台文章标签生成等普通 AI 功能。

### 2. 多模态看图开关 `vision_enabled`（迁移 `039` 新增列）

`companion_settings.vision_enabled` 取值：

- **`auto`（默认）**：用模型名识别（支持 Qwen-VL、GPT-4o/4.1/5、Claude 3/4、Gemini、GLM-4V、InternVL、豆包 Vision、DeepSeek-VL 等；排除 embedding/whisper/rerank/纯文本 deepseek）。
- **`on`**：强制开启。用户用的是多模态模型但型号名是网关自定义别名（如 `my-proxy-model-1`）时选这项。
- **`off`**：强制关闭，任何图片都不发送给模型。

如果用户发了图但当前是关闭/未识别状态，系统会在上下文里写明「你看不到图片」并指导用户去开，不会假装看懂。若开了图但接口拒绝 `image_url`（例如指向了纯文本模型），代码会自动剥离图片重试并在消息 `meta.vision_fallback` 留痕。

### 3. 语音识别（ASR）配置

- 语音转文字默认走 OpenAI 兼容的音频转写接口，模型默认 `paraformer-v2`（DashScope）或 `whisper-1`（OpenAI 兼容），可在「智能体设置 → 模型分层与语音识别」改 `asr_model` 与 `asr_base_url`。
- 浏览器端麦克风录音要求 **HTTPS 或 localhost**，裸 `http://IP` 会被浏览器拒绝麦克风权限。
- `/api/agent/transcribe` 只转文字不落库、临时文件即删；`/api/agent/voice` 会把音频保留到 `static/uploads/journal_audio/` 并把文件名记入 `posts.metadata`（回听接口校验 `author_id`）。迁移/备份时若在意语音文件，注意备份是否包含 `static/uploads/`（全量 ZIP 备份包含）。

---

## 三、后台调度器与定时任务的可靠运行

系统里有**三个容易混淆的后台机制**，运维时要分清：

### 1. 持久化后台任务队列 `background_tasks`（`services/task_queue.py`）

- **谁启动**：Web 进程启动时 `_maybe_start_task_worker()` 起内嵌 worker 守护线程。
- **什么时候不启动**（`app.py` `_should_start_background_worker()`）：
  - `TESTING=1` 或正在跑 pytest；
  - 环境变量 **`BACKGROUND_WORKERS_DISABLED=1`**；
  - `DEBUG=True` 且 Flask reloader 父进程（`WERKZEUG_RUN_MAIN != 'true'`）。
- **关键可靠性特性**：
  - **优先级 `priority`**（数字越大越先执行：聊天记忆反思 10、定时提醒 9、周期任务/简报 5、主动接话 2）。
  - **部分唯一索引去重**：同一 `(kind, dedupe_key)` 在 `pending/running` 中最多一条（迁移 `033` 配套）。重复入队抛 `sqlite3.IntegrityError` 属于**预期合并控制流**，代码捕获后记 **`DEBUG`** 日志并返回 `None`，**不会再打 WARNING 误导排查**。如果你看到非 UNIQUE 的 `enqueue background task failed: ...` WARNING，那才是真异常（如表不存在/磁盘满）。
  - **租约超时回收**：`running` 任务超时（`LEASE_TIMEOUT_SECONDS`）会被 `_reclaim_stale_running` 自动回收重新排队，超过最大重试次数才标 `failed` 并释放去重键，进程被 kill 也不丢任务。
  - 多 gunicorn worker 场景：多个进程同时抢队列靠数据库行更新与 `dedupe_key` 部分唯一索引防重，不会重复执行同一任务。

### 2. 智能体定时调度器（`services/agent/scheduler.py`）

- **谁启动**：`app.py` 的 `_maybe_start_agent_scheduler()` 起名为 `agent-scheduler` 的守护线程，每 **60 秒** tick 一次。
- **开关**：
  - 默认开启；
  - 只关智能体调度器、保留其他后台任务：`AGENT_SCHEDULER_ENABLED=0`（或 `false`/`no`）；
  - 关所有内嵌后台线程（worker + 备份调度 + 智能体调度）：`BACKGROUND_WORKERS_DISABLED=1`。
- **每分钟 tick 做什么**（所有动作都先通过 `agent_schedule_runs` 表 `(user_id, schedule_type, run_key)` `INSERT OR IGNORE` 原子占位或 `agent_reminders` 状态机占位，多进程不会重复发）：
  1. **到期提醒**：`claim_due_reminders` 把到期 `pending` 原子改为 `sending` 并入队 `agent_reminder`（入队失败且队列无活动记录时回滚占位）；发送成功后单次标 `sent`、周期提醒算下一期并回到 `pending`。卡在 `sending` 超 10 分钟自动回 `pending`。
  2. **简报/周审计**：检查各用户偏好到点（早 `morning_briefing_time`、晚 `evening_review_time`、周日 20:00 周审计）按日期 run_key 入队 `agent_briefing`。
  3. **自定义周期任务**：扫描启用的 `agent_scheduled_tasks`，本地时间过了 `time_of_day` 且星期匹配时按 `task_id:YYYY-MM-DD` 占位入队 `agent_scheduled_task`。
  4. **低频主动接话**：遍历开启伴侣的用户，先跑 `pre_check_proactive_gate`（开关、22:00–08:00 安静时段、全局 3 天冷却、30 分钟用户活跃内不打扰），过门槛后按 `proactive_check` 每小时限频占位，以低优先级（`priority=2`）投递 `companion_proactive`。

### 3. 外部 cron 调度模式（不想靠 Web 进程内嵌线程时）

适合 systemd timer、crontab，或 `gunicorn` 多实例下想统一外部调度的场景：

1. 在 Web 服务 `.env` 或 systemd 环境里设 `AGENT_SCHEDULER_ENABLED=0`（若连内嵌 worker 也想关掉设 `BACKGROUND_WORKERS_DISABLED=1`）。
2. 用 crontab **每分钟**调用（`--drain` 会在扫描后同步排空当前可领取的后台任务；脚本内部需避免再起重复内嵌线程）：

```bash
# crontab -e 示例（路径换成你的部署目录；建议用项目虚拟环境里的 Python）
* * * * * cd /path/to/my-blog && .venv/bin/python scripts/agent_scheduler.py --once --drain >> logs/agent_cron.log 2>&1
```

> `scripts/agent_scheduler.py` 在导入 `backend.app` **之前**就已经自己设置好了 `BACKGROUND_WORKERS_DISABLED=1` 和 `SKIP_SECRET_KEY_CHECK=1` 并加载 `.env`，所以 cron 命令本身不需要再手动加这些环境变量（也不要加 `TESTING=1`）。它和 Web 内嵌调度器即使短暂并存，也因为 `agent_schedule_runs` / `dedupe_key` 原子占位而不会重复触发。脚本参数：`--once`（只扫一轮退出）、`--drain`（扫完同步执行到期任务）、`--interval N`（不带 `--once` 时常驻循环的间隔秒数，默认 60）。

---

## 四、数据库迁移与 SQLite / FTS 兼容

### 1. 迁移运行器

- 迁移版本记录在 `schema_migrations` 表，注册表在 `backend/migrations/__init__.py` 的 `MIGRATIONS`（目前到 **`039_agent_vision_copilot`**）。
- 非 DEBUG 默认 `AUTO_MIGRATE=True`：启动 Web 服务会自动执行未应用迁移；失败会记入启动错误并阻止继续按“全部成功”启动（见 `backend/bootstrap/security.py`）。
- 手动执行与查看状态（先 `cd` 到项目根目录并激活虚拟环境）：

```bash
.venv/bin/python -m backend.migrations status   # 查看每项迁移是否已应用
.venv/bin/python -m backend.migrations          # 应用所有待执行迁移
```

- **重要版本提示**：
  - `036_agent_search_fts`：统一检索 FTS 表 `agent_search_fts` 与触发器（**已在代码中自动探测分词器能力**）；
  - `038_agent_autonomy`：周期任务表、确认令牌表、提醒重复列、多会话归档列、批注入索引；**删除旧部分唯一索引 `idx_companion_conversation_general`**（支持一个用户多个自由对话，保留单篇记录对话唯一索引 `idx_companion_conversation_post`）。
  - `039_agent_vision_copilot`：`companion_settings.vision_enabled` 列（默认 `'auto'`）。
  - 如果 `038` 之前在开发分支上生成过快照，正式代码已同步更新 `tests/schema_snapshot.json`，跑测试时会严格比对快照。

### 2. 服务器 SQLite 报 `no such tokenizer: trigram` 怎么办？

**不用升级 SQLite，现在不会报错了。** `036` 会先在一个独立内存 SQLite 连接里实测编译支持（不碰目标库事务）：
1. 支持 `trigram`（SQLite ≥ 3.34 常见）：建 `trigram` 索引；
2. 不支持 `trigram` 但支持 FTS5：降级为 **`unicode61`** 分词器（中文子串召回由按用户过滤后的 bigram `LIKE` 通道承担，向量 RRF 也不受影响），迁移正常成功并打印降级说明；
3. 连 FTS5 都没编译进 SQLite：**跳过虚拟索引表和触发器**（迁移仍成功），检索自动只走 `LIKE + 向量 RRF`。

若之前已经在旧版本失败过一次：`schema_migrations` 里不会记录 `036`（失败即停止并回滚记录），拉取带自动降级代码后重启服务或手动 `python -m backend.migrations` 即可续跑。另外 `036` 的触发器列表已统一纳入 `card_annotations`（offset `300000000`），手工重跑 `036.migrate()` 也会先清理全部 `trg_agent_fts_%` 触发器再重建，不会留孤儿触发器导致批注插入报错。

---

## 五、对外暴露 MCP 工具给桌面客户端

`scripts/mcp_server.py` 把 `TOOL_REGISTRY` 里的工具通过 stdio JSON-RPC（MCP 协议）暴露给 Claude Desktop、Cursor 等外部 MCP 客户端（脚本为兼容入口，协议实现位于 `backend/integrations/mcp.py`）。

- 参数：
  - `--user-id <int>`：以哪个系统用户身份读写数据（默认取首个管理员/用户；**务必指定你自己的账号 ID**）。
  - `--read-only`：只开放只读工具（`search_records`、`get_timeline`、`get_full_document`、`look_at_images` 等 `read` 组）和 `recall_memory`，外部模型不能改你的记忆、随记、提醒或草稿。
- Claude Desktop 配置示例（`claude_desktop_config.json`）：

```json
{
  "mcpServers": {
    "my-blog-agent": {
      "command": "/path/to/my-blog/.venv/bin/python",
      "args": ["/path/to/my-blog/scripts/mcp_server.py", "--user-id", "1"],
      "cwd": "/path/to/my-blog",
      "env": {
        "DATABASE_URL": "sqlite:////path/to/my-blog/db/simple_blog.db",
        "BACKGROUND_WORKERS_DISABLED": "1"
      }
    }
  }
}
```

MCP 里调用 `prepare_publish` 也只生成确认令牌、**不会直接发布文章**（真正发布必须走浏览器登录会话 + CSRF 调确认接口）。

---

## 六、评测运行（运维验收用）

- **离线确定性基线（免费、不碰真实库）**：

```bash
.venv/bin/python scripts/eval_companion.py
```

在临时目录新建 SQLite 跑完全部迁移，跑 27 项检索/时间线/记忆工具/动作约束/隐私泄漏/引用诚实用例，期望输出 `目标门槛全部达标: True`、隐私泄漏 `security_leak_count: 0`。它通过 `config.DATABASE_URL` 临时切换并在 `finally` 恢复原值，绝不污染真实库。

- **真实模型黄金集 `--live`**：

```bash
.venv/bin/python scripts/eval_companion.py --live --user-id 1 --limit 5 --output /tmp/live_report.json
```

默认**把当前数据库用 SQLite 在线备份 API 复制到临时快照文件**再在快照里开启伴侣跑（不污染真实对话/记忆/目标/提醒，并屏蔽外部推送）；只有显式加 `--in-place` 才直接写真实库。连续 3 题模型异常会提前终止，避免无效烧钱。详见 [评测手册](../development/evaluation.md)。

---

## 七、常见日志与报错对照表

| 日志 / 页面提示 | 含义与处理 |
|---|---|
| `[FAIL] fact-01 ... 请先在伴侣设置中开启功能` | 跑 `--live` 时的提示。旧版若直接对真实库检查开关会被拦住；新版默认在临时快照库中自动开启伴侣（真库需你确实配好 AI Key）。手动跑对话需到 `/admin/companion` 开启 `enabled` |
| `UNIQUE constraint failed: background_tasks.kind, background_tasks.dedupe_key` | **这是去重拦截正常工作的信号**：同 key 后台任务已在队列中，防止重复发提醒/简报。当前代码只对 `sqlite3.IntegrityError` 打 `DEBUG` 日志；若你还看到 WARNING 级别的这行，说明运行的还是旧代码，升级重启即可 |
| `no such tokenizer: trigram` | 旧版 `036` 硬编码 `trigram` 导致；新版已自动降级 `unicode61`（或纯 LIKE）。若看到说明代码未更新到含 PR #60 的版本，请拉最新代码重启 |
| `提醒状态已为 sent` / 提醒重复发 | 正常提醒流：`claim_due_reminders` 标 `sending` → 入队 → `dispatch_reminder_by_id` 写对话并 `finish_reminder_dispatch`。不要在入队成功后手动提前调 `finish_reminder_dispatch`，否则 worker 会因状态已是 `sent` 跳过真正发送 |
| `定时调度 tick 失败: ...` | `scheduler._scheduler_loop` 捕获到某轮异常，60 秒后还会重试；看异常详情是否为迁移未执行（表 `agent_scheduled_tasks` 不存在 -> 跑 `python -m backend.migrations`） |
| 定时任务页面能手动「立即运行」成功，但从不自动触发 | 检查是否设了 `AGENT_SCHEDULER_ENABLED=0` 或 `BACKGROUND_WORKERS_DISABLED=1`，或 cron 外部调度没配；用 `python scripts/agent_scheduler.py --once` 验证扫描逻辑本身 |
| 记忆/伴侣调用返回 401 / `AuthenticationError` | AI 密钥无效或欠费：到 `/admin/ai/configure` 检查当前选中的供应商行（密钥挂在供应商上，不在用户模型字段里），用「测试」按钮验证 |
| 推送到 Server酱/Telegram 返回未发送 | 在「智能体设置」点「发测试推送」看返回的 `error`/`reason`；Telegram 检查 Bot Token 与 chat_id 是否配对（先给 Bot 发过消息）；Webhook 目标 URL 若解析到内网或超时会被记录原因 |

更多通用运维排错（Nginx、数据库锁、权限、备份恢复）见 [通用故障排查手册](troubleshooting.md) 与 [部署指南](deployment.md)。
