# Simple Blog 文档中心

欢迎进入文档总索引。文档按**角色与用途**分成 6 个目录，旧的根目录散落文件已全部归位到对应子目录；历史报告和旧版本升级快照统一收进 `archive/`，尚未完成或用于追溯的待办与审查记录放在 `backlog/`。

> **版本覆盖说明**：本套文档覆盖当前 `main` 的迁移 `000_baseline`–`039_agent_vision_copilot` 与现有功能（含视觉多模态看图 `vision.py`、统一编辑器副驾驶 `/api/agent/copilot`）。逐文件目录树若与代码不一致，以代码与迁移注册表 `backend/migrations/__init__.py` 为准。

## 🧭 我该看哪一类？（按角色快速进入）

- **我是使用者，想把手里的功能用起来** → 进 [使用手册目录](user-guide/README.md)，先看 [功能清单](user-guide/feature-catalog.md) 和 [新手快速上手](user-guide/getting-started.md)。
- **我是站长/运维，要部署、升级、配 AI 与推送、排查问题** → 进 `admin/` 目录，先看 [部署指南](admin/deployment.md) 和 [个人智能体运维手册](admin/personal-agent-ops.md)。
- **我是开发者，想改架构、写工具、加迁移或接 API** → 进 `architecture/` 和 `development/` 目录，先看 [智能体技术架构](architecture/ai-agent-architecture.md)、[数据模型与迁移](architecture/data-model-and-migrations.md) 和 [API 参考](architecture/api-reference.md)。

---

## 1. `user-guide/` — 使用手册与功能清单

写给日常使用系统的用户，少术语、按场景说明怎么点、在哪找、有什么效果与边界。

- [使用手册导航](user-guide/README.md)
- [新手快速上手](user-guide/getting-started.md)——三种内容形态区分、手机与 PC 发法、隐私四档权限
- [全系统功能清单](user-guide/feature-catalog.md)——12 大类全部功能 + 入口 + 前置条件 + 快捷键 + 配置前置汇总
- [日常随记与语音速记手册](user-guide/quick-notes.md)——统一「+」弹窗、`/agent` 时间线、语音转写与保留音频、联动
- [个人伴侣与智能体使用手册](user-guide/companion-and-agent.md)——多话题、5 种交流方式、盲评、工具清单白话表、操作卡片、看图、点踩/重写、记忆管理与隐私
- [自动化、目标与简报推送手册](user-guide/automation-briefings-goals.md)——目标提案、周期提醒、自定义周期任务与静默规则、早/晚/周简报、Server酱/Telegram/Webhook 推送、花费审计
- [博客写作、知识库与 AI 副驾驶手册](user-guide/writing-and-knowledge.md)——Quill、草稿冲突、版本与回收站、图片工作台、知识库 BlockNote、卡片批注、统一副驾驶用法
- [搜索、命令面板与回顾手册](user-guide/search-and-review.md)——Cmd/Ctrl+K、混合检索与语义搜索、`/review` 热力图/那年今日/成长周审计、快捷键
- [Passkey 使用与设备管理手册](user-guide/passkey-operations.md)——绑定 Face ID / Touch ID、多设备与常见问题

## 2. `admin/` — 部署、升级与运维手册

写给站长、部署与运维人员。

- [部署指南](admin/deployment.md)——首次部署、systemd 服务、Nginx 反代、升级与备份回滚（顶部附 2026-12 现行版本 5 条必读）
- [启动与配置详解](admin/startup-and-config.md)——安装、启动、完整环境变量总表与常见问题
- [升级指南](admin/upgrade.md)——自动/手动升级、迁移与回滚（含 `033`–`039` 智能体迁移注意点）
- [快速升级与启动速查](admin/quick-upgrade.md)——一页式命令速查卡
- [个人智能体与伴侣运维手册](admin/personal-agent-ops.md)——三层配置入口分工、fast/chat/reason 模型分层、看图开关、ASR、推送渠道、内嵌 worker/调度器与 cron 模式、SQLite FTS 降级、MCP 客户端配置、常见日志对照
- [通用故障排查手册](admin/troubleshooting.md)——启动/数据库锁/FTS malformed/schema 快照/HTTPS 与 CSRF/静态缓存/图片/AI/备份恢复
- [自签 HTTPS（IP 访问）运维手册](admin/https-self-signed.md)——无域名 IP 访问证书生成、Nginx、iPhone/Mac 客户端安装与排错

目录外相关的部署模板：[`deploy/nginx/`](../deploy/nginx/) 与 [`deploy/systemd/`](../deploy/systemd/)。

## 3. `architecture/` — 技术架构与 API 文档

写给开发者与二次维护者。

- [总体架构](architecture/overview.md)——系统概述、项目结构、数据模型、蓝图与路由、应用工厂、安全与 AI 抽象（含新导读）
- [个人智能体与伴侣技术架构](architecture/ai-agent-architecture.md)——对话引擎 `deep_chat`、上下文与预检索、工具循环与 SSE 真流式、工具分级与发布令牌、混合检索 RRF、多模态注入与降级、记忆分层与防复活墓碑、编辑器副驾驶 `copilot.py`
- [数据库模型与迁移手册](architecture/data-model-and-migrations.md)——迁移规范与 `000`–`039` 全表、`posts` 统一多类型、`companion_*`/`agent_*` 表字段、部分唯一索引变更、FTS5 表与 rowid 偏移
- [后台任务队列与定时调度器](architecture/task-queue-and-scheduler.md)——`background_tasks` 部分唯一去重索引与日志语义、租约回收、全部任务 kind 分发表、每分钟 tick 四扫描块与提醒状态机
- [前端架构说明](architecture/frontend-architecture.md)——Quill 与 BlockNote 双前端、`static_file` / `vite_asset`、副驾驶前后端契约与选区/撤销细节、CSS 规范与 PWA
- [安全与权限模型](architecture/security-and-permissions.md)——三角色与装饰器、四档可见性与脱敏、伴侣自动/显式两条读取路径边界、CSRF/限流/CSP、SSRF 防护与一次性确认令牌
- [API 参考](architecture/api-reference.md)——公开/认证/Passkey/文章/分类标签/评论/搜索/回顾/知识库/AI/草稿等 API + 个人伴侣（含 SSE 与多话题）和 `/api/agent/*` 完整接口专章 + CSRF 豁免表

## 4. `development/` — 开发、测试、评测与工具链

- [测试指南](development/testing.md)——四部分测试体系、CI 四个 Job 说明、本地命令与代理 Fake-IP 注意事项
- [智能体评测手册](development/evaluation.md)——离线确定性 27 项基线与指标门槛；`--live` 30 题黄金集、快照隔离防污染与防烧钱、完整判分规则（含预期来源与拒答 judge）与报告字段
- [前端构建指南](development/frontend-build.md)——Node 环境、构建产物、开发模式与常见问题
- [脚本与工具链索引](development/scripts-guide.md)——`scripts/` 下 Shell/Python 脚本与 Flask CLI 命令分类说明

目录外的就近开发说明：
- [backend/README.md](../backend/README.md)（后端目录与图片清理工具说明）
- [scripts/README.md](../scripts/README.md)（脚本详细说明）
- [tests/README.md](../tests/README.md)（测试目录结构与约定）
- [extensions/browser/README.md](../extensions/browser/README.md) 与 [TESTING.md](../extensions/browser/TESTING.md)（Chrome/Edge 扩展安装、配置与测试）
- [extensions/safari/README.md](../extensions/safari/README.md)（Safari 扩展说明）

## 5. `backlog/` — 待办、优化与审查记录

> 这些文档记录特定时间点的审计发现和改进计划，部分条目可能已经在后续版本实现或状态发生变化。阅读时请注意其中的日期与「已完成」章节，不要当作当前用户手册。

- [backlog 目录说明](backlog/README.md)
- [工程化优化待办（2026-11）](backlog/engineering-backlog-2026-11.md)
- [交互与体验优化待办](backlog/optimization-backlog.md)
- [系统 Bug 审查报告（2026-12-21）](backlog/bug-audit-2026-12-21.md)
- [前端交互复核（2026-11）](backlog/frontend-interaction-review.md)

## 6. `archive/` 与 `superpowers/` — 历史归档

- [历史归档索引](archive/README.md)（历史设计/发现/计划/进度、`reports/` 各次优化验收报告，以及从根目录迁入的已完成交接 `handoff-card-inbox-ai-tidy.md`、旧版升级快照 `passkey-upgrade.md`、`upgrade-2026-09-personal-features.md`、重构说明 `knowledge-base-refactor.md`）
- `superpowers/`：项目使用的规划工具约定目录（`docs/superpowers/plans/`、`specs/`），原地保留，索引见 [superpowers/README.md](superpowers/README.md)。
