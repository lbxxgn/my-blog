# Simple Blog

个人博客 + 知识库 + **日常随记 + 个人智能体（伴侣）** 的一体化个人系统：支持多用户权限与 Passkey 快捷登录，内置 Quill 博客编辑器与 React/BlockNote 知识库编辑器、网页采集扩展，以及能长期记忆、主动执行任务、定时推送、看图并帮你一起改稿的个人 AI 伴侣。

## ✨ 核心能力一览

### 📝 内容创作与统一笔记
- **博客文章**：Quill 富文本 / Markdown / 源码三种模式；四档访问权限（公开 / 登录可见 / 密码保护 / 私密）；定时发布、软删除回收站、修订历史（保留 100 版）、多设备草稿自动同步与冲突恢复。
- **日常随记（统一速记）**：全站底部「+」一键记私密随记（默认私密、免确认不跳页、记住上次可见范围），支持语音转文字填入预览（默认不落库、临时音频即删）；统一存进 `posts` 笔记体系并自动合并历史日记时间线。
- **知识库**：独立空间 `/knowledge`，目录树拖拽分类 + BlockNote 块编辑器（React 19 + Vite 8），自动保存与草稿冲突恢复。
- **媒体优化**：图片自动压缩转 WebP、多尺寸 `srcset`、HEIC/AVIF 与 HDR 支持、图片工作台与灯箱查看。
- **导入导出与回顾**：JSON / Markdown 导入导出 ZIP；`/review` 写作热力图、那年今日与自动写入知识库的「个人成长周审计」。

### 🤖 个人智能体与伴侣
- **长期记忆与自我理解**：自然语言「记住 / 忘掉」（带墓碑防复活）、Agentic 记忆反思与 Dreaming 大整理（批次快照可回滚）、时序替代与 ACE 风格经验计数；正式断言、反证假设与 AI 误读自检笔记、相处规则、盲评双视角。
- **能动手做事的工具循环**：跨空间混合检索（博客/随记/知识库/日记/卡片/网页批注）、时间线与全文、标签与双向链、读网页正文（防 SSRF）、写私密随记、改私密笔记或未发布草稿（自动留版本快照）、整理标签分类、安全确认发布（模型不能直接发布，需用户点击一次性令牌卡片）。
- **主动做事与手机推送**：自定义自然语言周期任务（定时自动查资料干活，支持无新内容静默）、单次与周期重复提醒、早间简报 / 晚间复盘 / 周度成长审计；Server酱 / Telegram / Webhook 手机推送；低频主动接话接入后台定时调度（不开网页也能触发，严守安静时段与冷却）。
- **多模态看图与视觉反馈**：聊天「🖼️ 发图」、带图记录自动附图、模型主动调用看图工具（`look_at_images`）真正看图像素，本地图片自动编码压缩；工具进度 SSE 实时可见 + 工具后真流式输出 + 聊天气泡操作卡片与执行轨迹。
- **点踩与重写分离**：👍 秒存语感示例；👎 零模型秒回不改动原文、可选原因 chips；只有点「重写这条」才调模型重写并提炼经验。
- **编辑器统一 AI 副驾驶**：博客 Quill 侧栏与知识库 `AiPanel` 共用同一个 Agent 执行器（`POST /api/agent/copilot`），写作时能调记忆、搜旧素材、看图并生成可预览、可一键应用与撤销的正文/元数据提案；支持自由对话与选中段处理。
- **对话体验**：多会话话题切换/新建/重命名/归档、确定性预检索（不赌模型主动调工具）、模型三档分层（`fast_model` / `chat_model` / `reason_model`）、运行审计与成本统计、MCP stdio 工具服务。

### 🔍 搜索、安全与集成
- **统一混合检索**：FTS5（`trigram` 优先、自动降级 `unicode61` 或 LIKE+向量）+ 中文 bigram LIKE + 向量 RRF 融合；博客搜索页 `/search`、`/api/search/all` 与 `Ctrl/⌘+K` 命令面板同源。
- **多用户与安全**：`admin` / `editor` / `author` 三角色；Passkey / WebAuthn（Face ID / Touch ID）、受信任设备记住登录；CSRF、速率限制、bleach XSS 清洗、SSRF 防护与图片压缩防解压炸弹。
- **扩展与开放接口**：Chrome/Edge 扩展与 Safari 扩展采集网页和批注；MCP 工具服务（`scripts/mcp_server.py`）；丰富的 REST API（含 `/api/agent/*`、`/api/companion/*`）。
- **个人效率**：PWA 安装与离线兜底、暗色模式、`Ctrl/⌘+/` 全站快捷键帮助、移动端底部导航与下拉刷新。

> 📖 完整功能清单（含访问入口、设备、前置配置与快捷键）见 [全系统功能清单](docs/user-guide/feature-catalog.md)。

## 🧱 技术栈

- **后端**：Python 3.11+、Flask 3.1、SQLite（WAL + FTS5）+ 版本化迁移运行器、Jinja2、Bleach、Pillow、OpenAI SDK（兼容 DashScope / DeepSeek / 自定义 OpenAI 兼容接口）
- **传统前端**：Jinja2 + Vanilla JS（IIFE 模块）+ Quill 2（自托管于 `static/vendor/quill/`）
- **知识库编辑器前端**：React 19.3 + Vite 8 + BlockNote 0.55 + Mantine 9（产物在 `static/frontend/`，不入 git）
- **测试与质量**：pytest（非 e2e 单元/集成测试 + `tests/e2e/` Chrome CDP E2E）、vitest（前端单测）、ruff + compileall + Shell 语法检查（`make lint`）、CSS 重复选择器检查（`make css-check`）、传统/扩展 JS 语法检查（`make js-check`）、扩展同步与清单检查（`make extension-check`）、`pip-audit`、离线/在线智能体评测脚本

## 🚀 快速开始

```bash
git clone https://github.com/lbxxgn/my-blog.git
cd my-blog

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# 编辑 .env：设置强 SECRET_KEY、至少 12 位混合密码 ADMIN_PASSWORD（其余默认即可）

# 必须构建知识库 React 编辑器前端（需要 Node.js 22+，见 .nvmrc）
./scripts/build-frontend.sh

# 启动（非 DEBUG 默认 AUTO_MIGRATE=True 自动建表并应用迁移）
python backend/app.py
```

访问 `http://localhost:5001`（默认账号 `ADMIN_USERNAME`，默认 `admin`）。首次用 AI/伴侣前，登录后去 **AI 设置**（`/admin/ai/configure`）填写模型 API Key 并启用，再按需去 **伴侣设置**（`/admin/companion`）开启伴侣功能。

- 快速启动/环境变量详解：[启动与配置](docs/admin/startup-and-config.md)
- 一页式升级参考：[快速升级速查](docs/admin/quick-upgrade.md)
- 前端构建说明：[前端构建指南](docs/development/frontend-build.md)

## 📁 项目结构

```
my-blog/
├── backend/
│   ├── app.py                  # Flask 应用入口（创建实例 + 启动内嵌 worker / 智能体调度线程）
│   ├── config.py               # 配置项与环境变量读取（含安全校验）
│   ├── auth_decorators.py      # login_required / admin_required / role_required / api_key_required
│   ├── migrations/             # 版本化迁移（000～039）与运行器 __init__.py
│   ├── models/                 # 数据模型（posts、companion/*、companion_memory、agent_platform 等）
│   ├── routes/
│   │   ├── auth.py             # 登录、改密与 Passkey
│   │   ├── blog/               # 首页/详情/归档/搜索/移动端等
│   │   ├── admin/              # 后台文章、媒体、批量、导入导出、分类标签、用户、站点等
│   │   ├── api.py              # 公共 /api 路由
│   │   ├── ai/                 # /admin/ai（配置、目录、生成、整理、导师点评）
│   │   ├── knowledge_base.py   # 卡片与浏览器插件 API（/knowledge_base）
│   │   ├── knowledge.py        # 知识库空间页面与文档 API（/knowledge）
│   │   ├── agent.py            # /agent 页面与 /api/agent/* 智能体平台接口
│   │   ├── companion/          # /companion 页面与 /api/companion/* 伴侣接口（含 SSE 对话流）
│   │   ├── review.py           # /review 回顾页与统计 API
│   │   └── ...
│   ├── services/
│   │   ├── agent/              # 个人智能体平台：tools / search / notes / autonomy / briefings / scheduler / vision / copilot / eval
│   │   ├── companion_understanding/  # 上下文组装、深度对话引擎（deep_chat）
│   │   ├── companion_memory/   # Agentic 记忆、反思、反馈与 Dreaming
│   │   ├── companion_living/   # 相处规则、误读笔记、主动接话
│   │   ├── task_queue.py       # 持久化后台任务队列（租约回收、优先级、去重）
│   │   └── backup.py           # 全量备份与自动备份调度
│   ├── ai_services/            # 模型 Provider 适配（OpenAI 兼容/DashScope/DeepSeek）、Embedding、ASR、url_guard
│   └── utils/                  # 时间、文本清洗、markdown 渲染、asset_version 等
├── frontend/                   # React 知识库编辑器源码（Vite 构建到 static/frontend）
├── static/                     # 传统 CSS/JS、自托管 vendor、上传目录 uploads/、PWA sw.js
├── templates/                  # Jinja2 页面模板
├── extensions/                 # browser（Chrome/Edge）与 safari 扩展
├── deploy/                     # Nginx 与 systemd 示例配置
├── scripts/                    # 构建、备份、升级、迁移快照、智能体调度/MCP/评测脚本
├── tests/                      # pytest 测试、E2E（tests/e2e）、schema 快照与黄金问题集（tests/eval）
└── docs/                       # 文档中心（按角色与主题分目录，见 docs/README.md）
```

## 📚 文档导航（新目录结构）

**总索引：[docs/README.md](docs/README.md)**

| 分类目录 | 内容 | 代表文档 |
|---|---|---|
| `docs/user-guide/` | **使用手册与功能清单**（面向日常使用者） | [功能清单](docs/user-guide/feature-catalog.md)、[新手快速上手](docs/user-guide/getting-started.md)、[日常随记](docs/user-guide/quick-notes.md)、[伴侣与智能体手册](docs/user-guide/companion-and-agent.md)、[自动化与推送](docs/user-guide/automation-briefings-goals.md)、[写作与 AI 副驾驶](docs/user-guide/writing-and-knowledge.md) |
| `docs/admin/` | **部署、升级与运维手册**（面向站长/运维） | [部署指南](docs/admin/deployment.md)、[启动与配置](docs/admin/startup-and-config.md)、[升级指南](docs/admin/upgrade.md)、[个人智能体运维](docs/admin/personal-agent-ops.md)、[通用故障排查](docs/admin/troubleshooting.md)、[自签 HTTPS](docs/admin/https-self-signed.md) |
| `docs/architecture/` | **技术与架构文档**（面向开发者） | [总体架构](docs/architecture/overview.md)、[智能体架构](docs/architecture/ai-agent-architecture.md)、[数据模型与迁移](docs/architecture/data-model-and-migrations.md)、[任务队列与调度](docs/architecture/task-queue-and-scheduler.md)、[前端架构](docs/architecture/frontend-architecture.md)、[安全与权限](docs/architecture/security-and-permissions.md)、[API 参考](docs/architecture/api-reference.md) |
| `docs/development/` | **开发、测试与评测工具链** | [测试指南](docs/development/testing.md)、[评测手册](docs/development/evaluation.md)、[前端构建](docs/development/frontend-build.md)、[脚本索引](docs/development/scripts-guide.md) |
| `docs/backlog/` | **待办、优化与审查记录**（部分为历史审计快照） | [工程化待办](docs/backlog/engineering-backlog-2026-11.md)、[体验优化待办](docs/backlog/optimization-backlog.md) |
| `docs/archive/` | **历史归档**（已完成交接、旧版本升级说明、历史报告） | [归档说明](docs/archive/README.md) |

目录内的分模块 README（随代码就近维护）：[backend/README.md](backend/README.md)、[scripts/README.md](scripts/README.md)、[tests/README.md](tests/README.md)、[extensions/browser/README.md](extensions/browser/README.md)。

## 🧪 开发与测试

```bash
# 完整检查（lint + css-check + js-check + extension-check + pytest，CI backend 同标准）
make check

# 单独运行各项静态检查
make lint
make css-check
make js-check
make extension-check

# 测试（详见 docs/development/testing.md）
make test-unit          # 排除 integration 与 e2e
make test-integration   # integration 标记用例
make test-e2e           # 需要本机 Chrome，E2E=1 跑 tests/e2e（26 项）
make coverage           # 覆盖率报告（门槛 40%）

# 前端测试与构建
cd frontend && npm ci && npm test && npm run build && cd ..

# 智能体离线评测（免费、临时隔离库、不碰真实数据）
.venv/bin/python scripts/eval_companion.py
```

## 🚢 部署概要

- 支持直接运行（`python backend/app.py`）或 **gunicorn + systemd + Nginx**（推荐生产）。项目当前未提供官方 Docker 方案。
- 安装 systemd 服务：`sudo ./scripts/install-service.sh`（详见 [部署指南](docs/admin/deployment.md)）。
- HTTPS 方案：有域名可用常规证书；公网 IP 无备案域名场景有 [自签 HTTPS 脚本](docs/admin/https-self-signed.md)（注意裸 IP 不可用 Passkey）。

### 常用环境变量（完整见 `.env.example` 与 [启动配置说明](docs/admin/startup-and-config.md)）

| 变量 | 说明 |
|---|---|
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | 首次初始化管理员账号密码（建库后改密码走 `/change-password`） |
| `SECRET_KEY` / `DEBUG` | 生产必须换强随机 `SECRET_KEY` 并保持 `DEBUG=False` |
| `DATABASE_URL` | 默认 `sqlite:///db/simple_blog.db` |
| `AUTO_MIGRATE` | 非 DEBUG 默认 `True`（启动时自动执行未应用迁移） |
| `BACKGROUND_WORKERS_DISABLED` | 设 `1` 关闭全部内嵌后台线程（外部 cron 模式使用） |
| `AGENT_SCHEDULER_ENABLED` | 默认 `1`；设 `0` 只关闭智能体定时调度线程（保留任务队列 worker） |
| `PORT` / `HOST` | 仅 `python backend/app.py` 直接启动生效（默认 `5001` / `0.0.0.0`）；gunicorn 用 `--bind` |
| `FORCE_HTTPS` / `TRUST_PROXY_HEADERS` | HTTPS Secure Cookie 开关 / Nginx 反代真实 IP 开关（默认均 `False`） |
| `PASSKEY_RP_NAME` / `PASSKEY_RP_ID` / `PASSKEY_ALLOWED_ORIGINS` / `REMEMBER_DEVICE_DAYS` | Passkey 配置与受信任设备天数（默认 90 天） |
| `AI_DEFAULT_PROVIDER` / `AI_DEFAULT_MODEL` / `AI_REQUEST_TIMEOUT` / `AI_ALLOW_PRIVATE_BASE_URLS` | AI 全局默认与请求安全（API Key 在 `/admin/ai/configure` 配置存数据库，不在 `.env`） |
| `BACKUP_SCHEDULE_ENABLED` / `BACKUP_INTERVAL_DAYS` / `BACKUP_RETENTION_COUNT` | 自动备份开关（默认开）、周期（7 天）与保留份数（5 份） |
| `MAX_IMAGE_BYTES` / `MAX_IMAGE_DIMENSION` / `IMAGE_OPTIMIZATION_WORKERS` | 单图大小（50MB）、像素上限（8192）与优化线程数（4） |

## 许可证与贡献

- MIT License。
- 欢迎提交 Issue 与 Pull Request（提交前请跑 `make lint` 与相关 pytest 用例；数据库结构变更请附迁移与更新后的 `tests/schema_snapshot.json`）。
