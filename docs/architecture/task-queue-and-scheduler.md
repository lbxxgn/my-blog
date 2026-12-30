# 后台任务队列与定时调度器

本文讲清楚两个不同但配合工作的后台机制：
1. **持久化任务队列** `background_tasks`（异步干活、重试、优先级、去重、租约回收）；
2. **智能体定时调度器**（每分钟扫一遍到点的提醒/简报/周期任务/主动接话，把任务塞进上面的队列）以及 **自动备份调度器**。

---

## 一、持久化后台任务队列（`backend/services/task_queue.py`）

### 1. 表与索引

表 `background_tasks` 字段：`id, kind, dedupe_key, payload(JSON 字符串), status, attempts, max_attempts, run_after, locked_at, locked_by, last_error, priority, created_at, updated_at`。

关键索引：

- 领取索引：`idx_background_tasks_claim(status, priority DESC, run_after, id)`。
- 部分唯一去重索引（033 重建）：

```sql
CREATE UNIQUE INDEX idx_background_tasks_dedupe
ON background_tasks(kind, dedupe_key)
WHERE dedupe_key IS NOT NULL AND status IN ('pending', 'running');
```

### 2. `enqueue` 行为与日志语义

签名：`enqueue(kind, payload, dedupe_key=None, delay_seconds=0, max_attempts=3, priority=5) -> task_id | None`。

- 计算 `run_after`（UTC naive 字符串，当前 UTC + `delay_seconds`），插入一行 `status='pending'`。
- 若撞部分唯一索引抛 `sqlite3.IntegrityError`：**捕获后只打 `logger.debug`（记 `跳过重复后台任务入队`）并返回 `None`**，不打 WARNING。
  - 所以你在日志里看到 `WARNING ... enqueue background task failed: UNIQUE constraint failed: ...` 只可能来自旧代码；当前版本里 `Exception` 分支（如表不存在、磁盘满）才会打 `logger.warning` 并返回 `None`。
- 返回 `None` 对调用方的含义是「本次没有新建任务」——可能是已有相同 key 任务在排队（好事，已合并），也可能是 DB 异常。因此调度器在拿到 `None` 时会回查 `background_tasks` 是否有对应 `pending/running` 行，确认**没有**才释放 `agent_schedule_runs` 占位以便下一分钟重试。

### 3. Worker 循环、租约与重试

- 启动入口 `start_worker(app)`（`backend/app.py` `_maybe_start_task_worker()` 在符合 `_should_start_background_worker()` 时启动）：起后台守护线程循环 `_worker_loop(app, stop_event, interval)`，每次 `_claim_next()` 原子领取一条到期任务（`status='pending'`、`run_after <= now`，按 `priority DESC, run_after, id` 排序，更新 `status='running'`、`locked_at`、`locked_by`）。
- **租约回收 `_reclaim_stale_running`**：
  - 每次领取前先把 `locked_at` 超过 `LEASE_TIMEOUT_SECONDS` 的 `running` 任务检查一遍：`attempts >= max_attempts` 的直接标 `failed`（写 `last_error='任务租约超时且已达最大重试次数'`）并释放 `dedupe_key`；未超次数的标回 `pending` 并写 `last_error='任务租约超时，重新排队'`。
  - 进程中途崩溃也不会永久卡死队列，同一任务的其他进程实例也不依赖单机内存锁。
- **执行与退避**：`_run_task(app, task)` 从 `TASK_HANDLERS` 注册表按 `kind` 找到处理器（签名 `handler(app, payload, task)`）并同步执行；成功 `_finish(task)` 标 `done`；异常时 `logger.warning('background task %s failed: %s', ...)` 并调 `_finish(task, e)` 按 `attempts` 与 `max_attempts` 处理重试退避或最终失败。
- **处理器注册与分层规则**：内置 14 个 `kind` 在 `task_queue.TASK_HANDLERS` 中声明；扩展任务可用 `register_task_handler(kind, handler, replace=False)` 注册（默认禁止静默覆盖已有 `kind`）。队列层只依赖 `services` 与 `tasks`，**禁止反向 import `routes`**（由 `tests/architecture/test_layer_boundaries.py` 在 CI 中守护）。
- **手动排空**：`run_pending_tasks(app, max_tasks=100)` 同步循环领取并执行当前可领取任务，供 cron `--drain` 和测试使用。

### 4. 支持的全部任务 kind（`TASK_HANDLERS` 注册表）

| `kind` | 实际业务实现（由队列注册包装函数局部导入调用） | 干什么 |
|---|---|---|
| `review_weekly` | `services.weekly_review.run_weekly_review` | 每周回顾生成与任务状态回写 |
| `ai_title` | `services.post_ai.run_ai_title` | 异步 AI 生成文章标题 |
| `embedding` | `tasks.embedding_task.process_embedding` | 写入/更新文章或文档向量 |
| `companion_monthly` | `services.companion.review.process_monthly_review` | 月度理解与回顾生成 |
| `companion_profile` | `services.companion.profile.process_companion_profile` | 完整自我画像生成/更新 |
| `companion_observe` | `tasks.companion_understanding_task.process_observation_task` | 单篇记录证据观察提取 |
| `companion_consolidate` | `...process_consolidation_task` | 证据观察整合为假设与理解 |
| `companion_backfill_batch` | `...process_backfill_batch_task` | 历史深度回填分批任务（支持游标恢复与取消） |
| `companion_proactive` | `...process_proactive_task` | 低频主动接话检查与发送（模型可决定静默） |
| `companion_memory_reflect` | `services.companion.memory.run_memory_reflection_task` | 聊天后记忆反思抽取（`priority=10` 高优先，接收 `prior_tool_actions` 防重复） |
| `companion_memory_dream` | `services.companion.dream.run_memory_dream_task` | Dreaming 记忆大整理（带整批快照可回滚） |
| `agent_briefing` | `services.agent.briefings.run_scheduled_briefing_task` | 执行早/晚/周简报并更新 `agent_schedule_runs` 状态 |
| `agent_reminder` | `services.agent.notify.dispatch_reminder_by_id` | 发送提醒到对话流+推送渠道并推进状态（周期提醒算下一期） |
| `agent_scheduled_task` | `services.agent.autonomy.run_scheduled_task_background` | 执行一条自定义自然语言周期任务（035/038 之后的平台能力） |

### 5. 启动条件与环境变量

Web 服务器进程内通过 `start_background_services()` 幂等调用 `_maybe_start_backup_scheduler()`、`_maybe_start_task_worker()`、`_maybe_start_agent_scheduler()`（仅在 `__main__` 直接运行或 gunicorn 等 Web 服务器上下文启动；Flask CLI、脚本导入与测试进程不启动）。它们共享同一个前置判断 `_should_start_background_worker()`：

- `TESTING == '1'` 或 pytest 运行中：不启动；
- `BACKGROUND_WORKERS_DISABLED == '1'`：不启动；
- `DEBUG` 且 `WERKZEUG_RUN_MAIN != 'true'`（开发服务器 reloader 父进程）：不启动。

额外开关：
- `BACKUP_SCHEDULE_ENABLED=False`：只关自动备份；
- `AGENT_SCHEDULER_ENABLED=0/false/no`：只关智能体定时调度线程（worker 仍照常消费队列里的任务）。

---

## 二、智能体定时调度器（`backend/services/agent/scheduler.py`）

### 1. 运行机制

- 守护线程名 `agent-scheduler`，循环 `_scheduler_loop`：每次 `tick_due_jobs()` 捕获异常打 `logger.warning` 后 `stop_event.wait(60)` 再跑下一轮。
- 时间基准：`now_local = local_now()`（UTC+8 naive datetime）与 `now_utc = utc_now()` 分开传入；所有时间判断显式基于本地日期/星期，入库时间统一 UTC 字符串。
- 调度幂等表 `agent_schedule_runs`：
  - `claim_schedule_slot(user_id, schedule_type, run_key)` 执行 `INSERT OR IGNORE INTO agent_schedule_runs(... status='queued')`，返回 `rowcount > 0`（原子占位成功才继续投递，多进程只有一方赢）。
  - 若投递 `enqueue` 成功返回 `task_id`，计数加一（任务内部执行完再调 `update_schedule_run` 更新为 `'done'` 或 `'failed'`）。
  - 若 `enqueue` 返回 `None`，回查 `background_tasks` 里是否已有同 `dedupe_key` 的 `pending/running` 行；**没有**则删除刚才占位的 `agent_schedule_runs` 行，保证下一分钟还能重试。

### 2. `tick_due_jobs` 的四个扫描块（返回 `counts` dict）

| 扫描块 | 触发条件与 run_key | 入队参数（kind / priority / dedupe_key） |
|---|---|---|
| 到期提醒 | `claim_due_reminders` 将 `status='pending' AND remind_at <= now_utc` 的原子改为 `sending`（另把超 10 分钟的旧 `sending` 重置回 `pending`），最多 30 条 | `agent_reminder` / `priority=9` / `agent-reminder:<id>` |
| 简报与周审计 | `morning_briefing_enabled` 到 `morning_briefing_time`（run_key 为 `today_str`）；`evening_review_enabled` 到 `evening_review_time`（run_key `today_str`）；`weekly_audit_enabled` 且周日（`weekday()==6`）过 `20:00`（run_key `YYYY-Www` ISO 周） | `agent_briefing`（payload 带 `user_id, kind, run_key`）/ `priority=5` / `agent-briefing:<uid>:<kind>:<run_key>` |
| 自定义周期任务 | `agent_scheduled_tasks.enabled=1` 且本地时间 `_hhmm_reached(time_of_day)`；`weekly` 检查 `weekday()` 在 `weekdays` 列表内（空列表默认当天）；run_key 为 `f"{task_id}:{today_str}"`，`schedule_type='custom_task'` | `agent_scheduled_task`（payload 带 `user_id, task_id, run_key`）/ `priority=5` / `agent-sched-task:<id>:<today_str>` |
| 低频主动接话 | 开启伴侣用户先过 `pre_check_proactive_gate(user_id, now_local)`（伴侣开启、`proactive_enabled`、非 22:00–08:00 安静时段、距 `last_proactive_at` ≥3 天、最近 30 分钟无用户发言）；过门槛后按小时占位 `schedule_type='proactive_check'`、run_key `YYYY-MM-DD-HH` | `companion_proactive` / `priority=2` / `delay_seconds=5` / `companion-proactive:<user_id>`（与页面打开时 `maybe_enqueue_proactive_check` 的 dedupe_key 相同，两边互斥合并） |

> **为什么主动接话按小时占位而不是每次通过都发**：`pre_check_proactive_gate` 的 3 天冷却只在真正发出主动消息后才更新 `last_proactive_at`；如果模型这次决定沉默，冷却时间不变。按小时占位可以保证即使模型连续选择沉默，定时器最多每小时评估一次，不会每分钟刷一次模型调用。

### 3. 提醒状态机（含周期提醒）

`backend/models/agent_platform.py`：

```
pending ──claim_due_reminders──▶ sending ──入队 worker──▶ dispatch_reminder_by_id
   ▲                             │                           │
   │                     入队失败且无活跃队列行                 ├─ ok=True 且 repeat_type≠none:
   └────────────回退 pending◀─────┘                           │   算下一次 remind_at，status='pending'，写 last_sent_at/sent_at
                                                             └─ ok=True 单次提醒:
                                                                 status='sent'，写 sent_at
```

`compute_next_remind_utc(remind_at_utc, repeat_type, repeat_weekdays, now_utc)`：
- 先把原 `remind_at` 转成本地时间取出 `HH:MM`；
- `daily`：从今天 `HH:MM` 起找第一个**严格晚于当前本地时间且严格晚于原首次时间**的时刻；
- `weekly`：用 `repeat_weekdays`（空则用首次那天的 `weekday()`）在未来 8 天里找第一个星期匹配且晚于当前与首次时间的时刻；再 `local_to_utc` 转回 UTC 字符串。

---

## 三、自动备份调度器与外部 cron

- **自动备份调度器**：`backend/services/backup.py` 的 `start_backup_scheduler`（受 `BACKUP_SCHEDULE_ENABLED` 开关，默认开），默认每 `BACKUP_SCHEDULER_CHECK_MINUTES=60` 分钟检查一次是否到期（默认每 7 天、保留最近 5 份，`backups/.scheduler.lock` 文件锁避免多进程并发打包）。
- **外部 cron 跑智能体调度**：直接运行 `.venv/bin/python scripts/agent_scheduler.py --once --drain`（脚本内部自设 `BACKGROUND_WORKERS_DISABLED=1`，不会另起内嵌后台 worker；与 Web 内嵌调度器并存也有 `agent_schedule_runs` 占位与 `dedupe_key` 双保险，推荐在 Web 侧设 `AGENT_SCHEDULER_ENABLED=0` 明确只用一个调度来源）。

## 四、测试与手动验证方法

- 测试环境内嵌线程全部自动关闭（`TESTING=1`），单测直接调用 `tick_due_jobs(now_local=..., now_utc=...)` 控制虚拟时间后，再用 `run_pending_tasks(app)` 或 `_run_task` 验证执行结果。
- 检查队列积压：`SELECT kind, status, COUNT(*) FROM background_tasks GROUP BY kind, status;`；若大量 `pending` 不消费，确认 `BACKGROUND_WORKERS_DISABLED` 是否被意外设为 `1`（而外部 cron 又没跑 `--drain` 或未排空队列）。

### 定时发布兜底（文章 `publish_at`）

任务队列 worker 循环 `_worker_loop` 每 `DUE_POSTS_CHECK_INTERVAL_SECONDS`（默认 60 秒）调用一次 `publish_due_posts()`，启动时立即先补偿检查一次停机期间到期的文章；因此不需要访客访问页面也会按时发布（即使关闭智能体调度器 `AGENT_SCHEDULER_ENABLED=0` 也不受影响）。首页/详情/后台中的 `publish_due_posts_throttled` 页面兜底保留。发布采用条件 UPDATE 防多进程重复，公开日期 `created_at` 与 `updated_at` 设为原定 `publish_at`，并触发与手动发布一致的 FTS、向量与伴侣分析副作用。
