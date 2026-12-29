# Backend 工具文档

`backend/` 目录包含 Simple Blog 的后端代码与若干运维工具。

## 模块概览

| 文件/目录 | 说明 |
|----------|------|
| `app.py` | Flask `create_app()` 工厂与启动入口（装配细节拆在 `bootstrap/`） |
| `bootstrap/` | 配置装配、蓝图注册、安全中间件、静态资源、Flask CLI 命令 |
| `config.py` | 统一配置入口（路径、安全、数据库、上传、AI、Passkey 等） |
| `auth_decorators.py` | `login_required`、`admin_required`、`api_key_required` 等装饰器 |
| `logger.py` | 结构化日志与操作/错误/登录日志记录 |
| `models/` | 数据模型（含 `companion/` 包；`__init__.py` 聚合各领域 `__all__`） |
| `routes/` | HTTP 蓝图层，只处理请求/权限/响应，业务编排放在 `services/` |
| `services/` | 业务服务：`companion/`、`agent/`、`transfer/`（导入导出）、`task_queue.py`（任务注册表）等 |
| `ai_services/` | 模型/Provider 适配、模型工厂、Embedding、ASR 与结构化提示词执行 |
| `integrations/` | 外部协议适配（`mcp.py`：MCP stdio JSON-RPC 服务实现） |
| `utils/` | 工具函数（图片处理 `image_processor.py`、上传、清理、静态版本、模板助手等） |
| `tasks/` | 持久化队列任务 handler 与图片优化 worker |
| `migrations/` | 版本化数据库迁移（`000`–`039`）与运行器 |

> `backend/` 根目录只保留核心装配文件和 5 个极薄命令行兼容包装（`export.py`、`import_posts.py`、`import_blog.py`、`db_check.py`、`image_cleanup_tool.py`）。它们的实现已分别迁至 `services/transfer/`、`services/db_maintenance.py` 与 `services/media_cleanup.py`，新代码与测试请直接引用这些服务模块。

## 图片清理工具

整合了多个独立脚本的功能，用于检查和清理失效的本地/外部图片引用。

### 使用方法

```bash
# 检查本地图片（快速，默认试运行）
python backend/image_cleanup_tool.py local --dry-run

# 完整检查（包括外部 URL）
python backend/image_cleanup_tool.py all --check-external --dry-run

# 快速清理已知失效域名
python backend/image_cleanup_tool.py fast-clean

# 检查外部图片可访问性
python backend/image_cleanup_tool.py check-external

# 执行实际清理（不试运行）
python backend/image_cleanup_tool.py local --force
```

### 参数说明

- `--dry-run`: 试运行模式（默认），不实际修改数据库
- `--force`: 执行实际修改
- `--check-external`: 检查外部 URL（仅 `all` 模式有效）
- `--no-progress`: 不显示进度条

## 数据库管理

### 初始化数据库

```bash
python -c "from backend.app import app; from backend.models import init_db; init_db()"
```

### 运行完整性检查

```bash
python backend/db_check.py
```

### 运行迁移脚本

使用版本化迁移运行器（自动按序执行 `migrations/` 下未应用的迁移）：

```bash
python -m backend.migrations          # 应用所有未执行迁移
python -m backend.migrations status   # 查看迁移状态
```

## 生成扩展 API Key

推荐使用 Flask CLI（数据库连接遵循 `.env` 与 `DATABASE_URL`）：

```bash
.venv/bin/flask --app backend.app generate-api-key --username admin
```

也可使用兼容入口（支持 `--username`、位置参数或交互输入，可从任意工作目录运行）：

```bash
python3 extensions/browser/generate-api-key.py --username admin
```

明文密钥仅显示一次，数据库只保存 SHA-256 哈希。

## 配置说明

所有配置项在 `backend/config.py` 中：

- 数据库路径
- 上传文件夹
- 安全配置（密码、会话、CSRF、Passkey）
- AI 配置
- 静态资源优化配置

完整环境变量请参考项目根目录的 `.env.example`。

## 相关文档

- [完整 API 文档](../docs/architecture/api-reference.md)（含个人伴侣与 `/api/agent/*` 智能体接口）
- [总体架构](../docs/architecture/overview.md) 与 [个人智能体技术架构](../docs/architecture/ai-agent-architecture.md)
- [数据库模型与迁移](../docs/architecture/data-model-and-migrations.md)
- [快速升级速查](../docs/admin/quick-upgrade.md) 与 [部署指南](../docs/admin/deployment.md)
- [个人智能体运维手册](../docs/admin/personal-agent-ops.md)

## 注意事项

⚠️ **重要提示**：

1. 运行清理工具前会自动备份数据库
2. 建议先使用 `--dry-run` 模式查看清理计划
3. 确认无误后使用 `--force` 执行实际清理
4. 备份文件保存在 `backups/` 目录（而非 `db/backups/`）
