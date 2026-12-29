# 文档归档目录（`archive/`）

本目录保存**历史设计文档、阶段性进度、一次性交接记录、旧版本升级手册和历史优化/验收报告**。

这些文件写于各自时间点，可能引用已经删除或重构的文件、旧目录结构或已下线/重定向的功能（例如旧语音速记入口、卡片独立页面入口、`static/css/bundle.css`、`static/js/bundle.js` 等）。**它们仅用于追溯历史决策过程，不代表当前实现或现行操作步骤。**

## 一、现行文档入口

- [文档中心总索引](../README.md)
- [全系统功能清单](../user-guide/feature-catalog.md)
- [总体架构](../architecture/overview.md) 与 [个人智能体技术架构](../architecture/ai-agent-architecture.md)
- [部署指南](../admin/deployment.md)、[升级指南](../admin/upgrade.md) 与 [个人智能体运维手册](../admin/personal-agent-ops.md)
- [测试指南](../development/testing.md) 与 [智能体评测手册](../development/evaluation.md)

## 二、本目录文件说明

### 历史设计与阶段性记录（原 `archive/` 根下）

- `design.md` — 早期架构/设计方案记录
- `findings.md` — 早期问题调研发现记录
- `task_plan.md` — 早期任务拆分计划
- `progress.md` — 早期执行进度记录

### 从 `docs/` 顶层迁入的已完成 / 历史版本文档（2026-12 整理迁入）

- `handoff-card-inbox-ai-tidy.md` — 2026-09 个人版优化清单第 7–11 项一次性交接文档（相关卡片收件箱/整理后续已演进）
- `passkey-upgrade.md` — Passkey 上线时的升级手册（现行 Passkey 使用见 [Passkey 手册](../user-guide/passkey-operations.md)，现行部署见 [部署指南](../admin/deployment.md)）
- `upgrade-2026-09-personal-features.md` — 2026-09「个人效率功能版」升级部署指南快照（现行升级流程见 [升级指南](../admin/upgrade.md)）
- `knowledge-base-refactor.md` — 知识库独立空间重构说明快照（现行写作与知识库说明见 [写作、知识库与副驾驶手册](../user-guide/writing-and-knowledge.md)，前端结构见 [前端架构说明](../architecture/frontend-architecture.md)）

### 子目录 `reports/` — 各阶段优化与验收报告

- 后端优化指南与完成报告、项目验收报告、团队优化报告、启动指南旧版
- 早期迁移说明、探索报告、前端性能报告、懒加载报告、页面加载优化总结、安全审计与修复记录

详见 [`reports/`](reports/)（README 见 [`reports/README.md`](reports/README.md)）。
