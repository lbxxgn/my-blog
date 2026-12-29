# Simple Blog 测试指南

测试按**被测层与领域**分目录组织，根目录只放公共配置、共享 fixture、schema 快照与说明文档，不再平铺大量 `test_*.py` 文件，也不再手写逐文件清单（历史手写清单曾与代码漂移十余个文件）。查看实时文件与用例列表：

```bash
.venv/bin/python -m pytest --collect-only -q
```

## 📁 目录结构

```text
tests/
├── conftest.py                 # 共享 fixtures、日志/上传目录隔离、unit/integration 自动标记
├── architecture/               # 分层依赖、目录布局、测试布局与路由契约守护测试
├── core/                       # 应用工厂、bootstrap、CLI、日志、Markdown/文本/时间等核心工具测试
├── models/                     # 数据模型与边界行为测试
├── migrations/                 # 迁移运行器、回滚、schema 快照与 SQLite schema 测试
├── services/                   # 服务层测试（任务队列、备份、导入导出、DB/图片维护、检索回退等）
├── routes/                     # HTTP 蓝图、后台、博客、API、草稿、PWA 与搜索路由测试
├── knowledge/                  # 知识库空间、编辑器 API、内容格式与卡片接口测试
├── ai/                         # AI Provider、AI 路由、Embedding 与 SSRF URL 防护测试
├── companion/                  # 个人伴侣对话、画像、决策、理解、记忆、相处规则等测试
├── agent/                      # 个人智能体自主性、copilot、视觉、平台集成与评测安全测试
├── security/                   # 权限装饰器、密钥加密、Web 安全与 IDOR 回归测试
├── media/                      # 图片处理、HDR、图片清理、优化任务、路径查找与站点图标测试
├── tooling/                    # 工具脚本、扩展门禁、Makefile 检查与 Markdown 链接守护测试
├── e2e/                        # 真实 Chrome DevTools Protocol E2E（默认跳过，E2E=1 开启）
├── eval/                       # 离线评测黄金问题集（golden_questions.json）
├── visual/                     # 手动布局/视觉/扩展选区测试 HTML 页
├── schema_snapshot.json        # schema 快照（由 scripts/generate_schema_snapshot.py 生成）
└── schema_snapshot_utils.py    # schema 快照导出辅助（供迁移/快照测试导入）
```

所有目录含测试用例的子包均带有 `__init__.py`，保证 `tests.<子目录>.test_*` 模块路径唯一，避免同名测试文件冲突（如 `tests/knowledge/test_routes.py` 与 `tests/routes/` 下其它测试）。

## 🏷️ 单元 / 集成 / E2E 标记口径

- **`unit`**：不使用数据库/Flask client 共享 fixture 的纯逻辑测试（或仅使用 `tmp_path` 等无共享服务 fixture）。
- **`integration`**：使用了 `temp_db`、`client`、`csrf_client`、`test_user` 等数据库/Flask 应用 fixture，或开发者显式标了 `@pytest.mark.integration` 的测试。
- **`e2e`**：`tests/e2e/` 下的真实浏览器测试，未设 `E2E=1` 时自动跳过。

标记由根 `conftest.py` 在收集时自动补齐，保证 `unit` 与 `integration` 互斥且覆盖全部非 E2E 用例。常用命令：

```bash
make lint css-check js-check extension-check   # 全部静态门禁（make check 已包含）
make test-unit          # 只跑 unit 标记（排除 integration 与 e2e）
make test-integration   # 只跑 integration 标记（排除 e2e）
make test               # pytest 全部用例（E2E 未设 E2E=1 时自动跳过）
make test-images        # 图片相关测试集
make test-e2e           # 真实浏览器 E2E（需要 Chrome/Chromium）
make coverage           # 覆盖率检查（门槛 40%，含 branch）
```

也可直接运行：

```bash
.venv/bin/python -m pytest tests/routes/test_strict_keyword_search.py -q
E2E=1 .venv/bin/python -m pytest tests/e2e -q
E2E=1 .venv/bin/python -m pytest tests/e2e/test_kb_editor_workflows.py -q
```

## 🌐 浏览器 E2E（`tests/e2e/`）

- 基础设施：`conftest.py` 启动独立的临时 SQLite + Flask 子进程（随机空闲端口、关闭限流与自动备份），`e2e_browser` 启动独立 Profile 的 Headless Chrome；`harness.py` 提供 CDP 封装（`goto`、`set_value`、`click`、`fetch_json` 等）。
- 前端依赖：涉及 BlockNote 编辑器的用例需要先有 Vite 构建产物（`./scripts/build-frontend.sh`）；CI 的 `e2e` job 会先执行前端构建再运行 `E2E=1 pytest tests/e2e`。
- 原根目录手动 BlockNote 冒烟脚本已删除，其初始化契约、AI 面板、防抖自动保存与图片上传冒烟检查已整合进 `tests/e2e/test_kb_editor_workflows.py` 并纳入 CI 自动执行；扩展 API、新旧路径兼容、移动端鉴权、全站静态资源加载与搜索分页覆盖见 `tests/e2e/` 下其它用例。
- 覆盖入口 `scripts/mcp_server.py`、命令行兼容包装等子进程测试请确保使用临时 `DATABASE_URL` / `EXPORT_DIR`，不要触碰本地真实 `db/`。

## Schema 快照

`tests/schema_snapshot.json` 记录 `init_db + 全部迁移` 后的表/索引结构，`tests/migrations/test_schema_snapshot.py` 会在 CI 中比对。修改模型或迁移后运行：

```bash
.venv/bin/python scripts/generate_schema_snapshot.py
```

数据库结构变更请附新版本迁移（`000`–`039` 已发布版本不可重命名或重排）并更新快照。更完整的开发说明见 [测试文档](../docs/development/testing.md) 与 [脚本索引](../docs/development/scripts-guide.md)。

## 持续集成

`.github/workflows/ci.yml` 包含 4 个 job：`backend`（构建前端后跑 `make check`）、`frontend`（`npm ci`、Vitest、`tsc && vite build` 与 manifest 校验）、`e2e`（构建前端、安装 Chrome 后跑 `E2E=1 pytest tests/e2e`）和 `audit`（`pip-audit`）。
