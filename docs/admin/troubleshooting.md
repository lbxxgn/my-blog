# 通用故障排查手册

这份手册按「现象 → 怎么确认 → 怎么处理」整理通用运维问题（启动、数据库、迁移、登录、静态资源、图片、备份、AI）。个人智能体与调度器专项问题请同时看 [个人智能体运维手册](personal-agent-ops.md)。

## 一、先查这三个地方（90% 问题从这里找到线索）

1. **应用日志**：默认在 `logs/app.log`（历史按天滚动文件 `logs/app.log.YYYY-MM-DD`），错误也会输出到 systemd journal 或 gunicorn 错误输出。
   ```bash
   tail -n 200 -f logs/app.log
   journalctl -u simple-blog -f --no-pager -n 100   # 使用 systemd 部署时
   ```
2. **健康检查接口**：
   - `/healthz`：进程存活检查（不查数据库）；
   - `/readyz`：就绪检查（含数据库探测），返回非 200 说明数据库连接或文件权限有问题。
3. **迁移状态**：
   ```bash
   .venv/bin/python -m backend.migrations status
   ```

## 二、启动失败与配置问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 启动直接报 `SECRET_KEY` 不安全 / 未设置 | 生产环境 `SECRET_KEY` 还是默认值或过短（config 有安全校验） | `.env` 里设置随机密钥：`python3 -c "import secrets; print(secrets.token_hex(32))"` |
| 启动后管理员密码不是你设的 | `ADMIN_PASSWORD` 只在**首次建库/首次引导创建管理员**时生效，之后改 `.env` 不会覆盖已存在用户密码 | 用后台用户管理重置，或 CLI/脚本改密；不要反复删库 |
| 非 DEBUG 启动时迁移报错导致服务不启动 | `AUTO_MIGRATE=True` 时启动自动迁移，某条迁移失败 | 手动跑 `.venv/bin/python -m backend.migrations` 看具体报错（迁移是事务性的，失败会回滚该步，不会污染 `schema_migrations` 版本记录） |
| 改了 `.env` 端口/地址不生效 | 用 **gunicorn** 启动时监听地址由 gunicorn `--bind` 参数决定，`HOST`/`PORT` 只对 `python backend/app.py` 直接启动有效 | 修改 `deploy/systemd/simple-blog.service.example`（或服务器 systemd unit）里的 `--bind` 后 `systemctl daemon-reload && systemctl restart simple-blog` |
| `DEBUG=True` 下后台任务不跑 | Flask 开发服务器 reloader 父进程不启动 worker，只有子进程（`WERKZEUG_RUN_MAIN=true`）启动 | 正常现象；生产用 gunicorn，不要开 DEBUG |

## 三、数据库、SQLite 与锁问题

| 现象 | 原因 | 处理 |
|---|---|---|
| `database is locked` / 写入偶发超时 | 多个进程同时写同一 SQLite 文件、外部 cron 与 Web 并发重事务或长事务未提交 | 确认 `DATABASE_URL` 路径指向同一个文件（不要有的进程读 `/app/db/simple_blog.db` 有的读相对路径不同文件）；检查备份/cron 脚本是否占着写锁；必要时分批跑回填 |
| `no such table: ...`（如 `agent_scheduled_tasks`） | 迁移没跑全或手动指定了另一个空的 `DATABASE_URL` 文件 | 用服务**完全相同的环境变量**执行 `.venv/bin/python -m backend.migrations status` 检查，补齐迁移 |
| `no such tokenizer: trigram` | 服务器 SQLite 版本老且运行的是未含 PR #60 的旧代码 | 拉取最新代码（`036` 已自动探测降级 `unicode61`/无 FTS5），执行 `python -m backend.migrations` 并重启 |
| `database disk image is malformed`（FTS 相关） | 历史版本手维护外部内容 FTS5（`posts_fts` 是 external content 表）用普通 `DELETE` 导致索引页异常 | 仓库迁移 `037_fix_posts_fts_triggers` 专门恢复标准触发器并执行 `INSERT INTO posts_fts(posts_fts) VALUES('rebuild')` 重建索引；确保 `037` 已应用（`status` 检查） |
| 数据库文件在哪 | 默认 `db/simple_blog.db`（`DATABASE_URL=sqlite:///db/simple_blog.db`），可能还有 `-wal`/`-shm` 文件 | **不要在进程运行中直接 `cp` `.db` 主文件做热备份**（WAL 里未合并的数据会丢）；用后台「备份」或 SQLite 在线备份 API（如评测脚本的 `.backup()`），或停服后备份 |

## 四、迁移与 schema 快照问题（开发/维护者）

- **改了模型表结构后测试报 schema 不一致**：仓库有 `tests/schema_snapshot.json` 严格比对测试。新增迁移后运行：
  ```bash
  .venv/bin/python scripts/generate_schema_snapshot.py
  .venv/bin/python -m pytest tests/migrations/test_schema_snapshot.py -q
  ```
- **新迁移脚本报错**：
  - 必须提供幂等 `migrate()` 并注册到 `backend/migrations/__init__.py` 的 `MIGRATIONS` 末尾（只追加不改旧条目）；
  - 加列统一用 `backend.utils.sqlite_schema.add_columns_if_missing`（先读 `PRAGMA table_info`），建索引用 `CREATE INDEX IF NOT EXISTS`，事务统一用 `backend.migrations._utils.transaction()`；
  - 外键与部分唯一索引变更（如 `038` 删 `idx_companion_conversation_general`）写在同一事务里，方便失败整体回滚。
- **本地真实库太旧不要拿来跑测试**：`tests/conftest.py` 使用 `temp_db`（复制 `init_db() + 全部迁移` 的模板库），pytest 不会动你的 `db/simple_blog.db`。但手工跑 `python -m backend.migrations` 会作用在当前 `.env` 指向的库，执行前先备份。

## 五、登录、Cookie、HTTPS 与反向代理

| 现象 | 原因 | 处理 |
|---|---|---|
| 登录成功立刻又掉回未登录、或 POST 报 `400 CSRF` | HTTPS 站点没开 `FORCE_HTTPS=True`，或反向代理后 Flask 认为当前是 `http://` 生成 Secure/Origin 不匹配；跨域直接调页面表单没带 CSRF | Nginx 反代后设 `TRUST_PROXY_HEADERS=True` 和 `FORCE_HTTPS=True`；确认 Nginx 传了 `X-Forwarded-Proto $scheme`；`TRUST_PROXY_HEADERS` 只应在应用端口不直接暴露公网时开启 |
| 登录触发 `429 Too Many Requests` | 密码输错多次触发限流，或反代没开 `TRUST_PROXY_HEADERS` 导致所有用户共用一个代理 IP 计数 | 稍等限流窗口过去，配置 `TRUST_PROXY_HEADERS=True` 恢复真实客户端 IP |
| Passkey 报「域名无效」或按钮不出现 | 用裸 IP 或 `http://127.0.0.1` 访问（Passkey 要求域名 + HTTPS；本地只认 `localhost`） | 本地用 `http://localhost:5001`；生产用域名 + 正规证书（或 sslip.io 方案，见 [自签 HTTPS 手册](https-self-signed.md) 中的边界说明） |
| 静态资源更新了但浏览器还是旧 JS/CSS | 浏览器缓存旧 URL，或 `static/manifest.json` 没刷新 | 模板用 `static_file('js/xxx.js')` 读 `static/manifest.json` 生成带 hash 的 `?v=` 参数；改完传统 JS/CSS 后跑 `.venv/bin/python scripts/generate_manifest.py` 并确认 `manifest.json` 已更新（注意它是 gitignore 文件，服务器上需现场生成或随构建流程生成） |

## 六、前端编辑器不加载 / 样式异常

| 现象 | 原因 | 处理 |
|---|---|---|
| `/knowledge` 知识库编辑器空白、提示资源 404 | React 前端构建产物 `static/frontend/` **不入 git**，服务器拉代码后没构建 | 执行 `./scripts/build-frontend.sh`（需 Node ≥ 22，见 `.nvmrc`；脚本会在依赖变化时 `npm ci` 再 `npm run build`），生成 `static/frontend/.vite/manifest.json` |
| 手动 `npm run build` 报 Node 版本或内存错 | 系统 Node 太老 | 按 `.nvmrc` 切 Node 22+；`tsc && vite build` 若类型报错看具体报错文件 |
| 改样式后 CI `css-check` 挂 | 项目要求同一 CSS 文件内不允许重复选择器 | 运行 `.venv/bin/python scripts/css_clean.py --check static/css/*.css` 找到重复选择器并合并，不要简单追加同名覆盖块 |

## 七、图片与上传问题

| 现象 | 处理 |
|---|---|
| 上传报「图片过大」 | 全局请求上限 100MB，单图默认 50MB（`MAX_IMAGE_BYTES`）；像素上限默认 8192（`MAX_IMAGE_DIMENSION`，防解压炸弹）；调大配置后同步检查 Nginx `client_max_body_size` 是否也限制了 |
| HEIC / WebP 打不开或优化慢 | 确认虚拟环境装了 Pillow（及 `pillow-heif` 等 requirements 内依赖）；图片优化走后台线程池（线程数 `IMAGE_OPTIMIZATION_WORKERS`，默认 4），刚上传时首屏先用原图，优化完成后异步替换为优化图 |
| 文章图片 404 / 被误判可清理 | 运行 `python backend/image_cleanup_tool.py --dry-run` 先看报告，**不要不加确认强删**；清理工具会自动先备份数据库，备份在 `backups/` |

## 八、AI 与模型调用问题

- **AI 按钮提示未启用 / 未配置**：
  1. 去 `/admin/ai/configure` 确认 AI 总开关已开；
  2. 当前选中的供应商要有 API Key（存 `ai_providers.api_key` 加密字段）；
  3. 模型名要存在于该供应商可用模型或自定义模型里（可在 `/admin/ai/catalog` 给供应商添加模型）；
  4. 点页面「测试」按钮看接口真实返回（Base URL 错误、模型名拼错、供应商欠费都会直接显示原因）。
- **AI Base URL 报 `UnsafeBaseUrlError` / 指向内网被拒绝**：这是防 SSRF 保护默认禁止模型 Base URL 指向私网/回环 IP。只有当你明确接了**自己本地自建**的模型服务时，才在环境变量里设 `AI_ALLOW_PRIVATE_BASE_URLS=true`（云元数据 169.254.169.254 和链路本地地址**始终禁止**）。
- **AI 超时**：调大 `AI_REQUEST_TIMEOUT`（默认 60 秒）和必要时 `AI_REQUEST_MAX_RETRIES`（默认 1，重试太多次反而放大等待时间）。

## 九、备份、升级与回滚

- **手动备份**：后台 `/admin/backup` 一键下载 ZIP，或运行 `./scripts/backup.sh`。
- **自动备份**：默认每 7 天一次、保留最近 5 份（`BACKUP_SCHEDULE_ENABLED`、`BACKUP_INTERVAL_DAYS`、`BACKUP_RETENTION_COUNT`、`BACKUP_SCHEDULER_CHECK_MINUTES`），产物在 `backups/`。注意多 worker 下备份调度器也有内嵌线程，依赖文件锁避免重复打包（`.scheduler.lock`）。
- **恢复备份**：
  - 单文件 ZIP 大小与解压总大小上限由 `BACKUP_MAX_RESTORE_MB`（默认 4096 MB）限制；
  - 恢复前系统会先自动做安全备份；恢复后如配置了 `BACKUP_RESTART_COMMAND`（如 `systemctl restart simple-blog`）会执行重启，否则按页面提示手动重启；
  - 恢复数据库后建议跑一次 `.venv/bin/python -m backend.migrations` 确认代码版本比备份库新时迁移补齐。
- **版本升级与回滚**：优先用 `./scripts/upgrade.sh`、`./scripts/verify_upgrade.sh`、`./scripts/rollback.sh`；手动流程与注意事项见 [升级指南](upgrade.md) 和 [快速升级速查](quick-upgrade.md)。
