# 测试文档

> **测试体系现状（2026-12 补充）**：下方按目录职责列出测试查找方式与运行入口。当前测试体系由四部分组成：
>
> 1. **pytest 后端单元与集成测试**：使用 `tests/conftest.py` 的 `temp_db` 隔离临时库（session 级 `schema_template` 由 `init_db() + 全部迁移` 生成，每用例复制成新 SQLite 文件，**绝不触碰 `db/` 真实数据库**）。
> 2. **真实 Chrome 浏览器 E2E**：`tests/e2e/` 下的用例不依赖 Playwright 库，直接用 `tests/e2e/harness.py` 通过 Chrome DevTools Protocol（CDP）驱动本机 Chrome/Chromium。默认 skip，需显式 `E2E=1` 运行。
> 3. **前端 vitest 测试**：`frontend/src/lib/api.test.ts`（含统一副驾驶 `runAgentCopilot`）、`frontend/src/hooks/useAutoSave.test.tsx`（草稿冲突与保存）、`frontend/src/components/AiPanel.test.tsx`（副驾驶交互与提案应用）等。
> 4. **智能体评测基线**：`scripts/eval_companion.py`（离线确定性基线 27 项 + `--live` 真实模型黄金集，见 [智能体评测手册](evaluation.md)）。

## 🚀 CI 与本地门禁速查

仓库 CI 配置在 `.github/workflows/ci.yml`（`push` 与 `pull_request` 触发，`contents: read` 最小权限，同分支并发自动取消旧任务），共 4 个并行/依赖任务：

| CI Job | 执行内容 | 本地对应命令 |
|---|---|---|
| `backend` | Python 3.11 + 装依赖 → `./scripts/build-frontend.sh`（先生成 Vite manifest，部分后端模板测试依赖它）→ `make check` | `make check`（= `lint` + `css-check` + `js-check` + `extension-check` + `pytest tests/ -q`；不带 `E2E=1` 时 e2e 自动 skip） |
| `frontend` | Node（按 `.nvmrc`）→ `cd frontend && npm ci` → `npm test` → `npm run build`（`tsc && vite build`）→ 断言 `static/frontend/.vite/manifest.json` 存在 | `cd frontend && npm ci && npm test && npm run build` |
| `e2e` | `needs: [backend, frontend]`，先构建前端，装 Chrome 环境 → `pytest tests/e2e -q`（workflow 内设置 `E2E=1`） | `E2E=1 .venv/bin/python -m pytest tests/e2e -q` |
| `audit` | `pip-audit -r requirements.txt --ignore-vuln CVE-2026-137940`（依赖漏洞扫描；对 Pillow 某条暂不涉及本项目的 `ImageMath` 漏洞 advisory 暂时豁免，升级修复版后应移除） | `python -m pip install pip-audit && pip-audit -r requirements.txt --ignore-vuln CVE-2026-137940` |

常用本地命令：

```bash
make lint          # compileall + ruff check（backend tests scripts extensions）+ bash -n（全量 .sh）
make css-check     # 检查所有 CSS 无重复选择器
make test          # pytest tests/ -q（默认非 E2E）
make test-unit / test-integration / test-images
E2E=1 .venv/bin/python -m pytest tests/e2e -q   # 本机装有 Chrome 时跑真实浏览器 E2E

# 只想跳过 e2e 目录跑非 e2e 全量（适合后台长任务）：
.venv/bin/python -m pytest --ignore=tests/e2e -m "not e2e" -q
```

> **本机代理 Fake-IP 注意事项**：若开发机开了 TUN 代理把外部域名解析到 `198.18.x.x`（保留段 IP），涉及 `validate_ai_base_url` 校验外部域名的少数测试（如 `tests/ai/test_providers.py` 中默认 OpenAI Base URL 校验、`tests/ai/test_embeddings_client.py` 默认 Base URL 校验）会在本机因「解析到保留/内网地址」抛 `UnsafeBaseUrlError`；GitHub Actions 公网 DNS 下这些测试正常 PASS。可用 `--deselect` 在本机排查其他功能时跳过它们。

---

## 📊 测试目录结构

测试按被测层与领域分目录组织，`tests/` 根目录只保留 `conftest.py`、schema 快照与 README；各目录职责与 `tests/README.md` 一致：

| 目录 | 覆盖重点 |
|---|---|
| `tests/architecture/` | 分层依赖方向、包 `__init__` 约束、模块/文件归位与路由契约守护 |
| `tests/core/`、`tests/models/`、`tests/migrations/` | 应用启动、通用工具、数据模型、迁移与 schema 快照 |
| `tests/services/`、`tests/routes/` | 服务层逻辑与 HTTP 蓝图/页面/API 路由 |
| `tests/knowledge/` | 知识库空间、卡片接口、BlockNote 编辑器后端 API |
| `tests/ai/`、`tests/companion/`、`tests/agent/` | AI 适配与生成路由、伴侣子域、智能体平台/MCP/评测安全 |
| `tests/security/`、`tests/media/`、`tests/tooling/` | 权限与安全、图片处理/清理/优化、脚本与 CI 门禁 |
| `tests/e2e/` | 真实 Chrome 浏览器端到端测试（`E2E=1` 开启，CI 独立 job 执行） |
| `tests/eval/`、`tests/visual/` | 离线评测数据与手动布局/扩展测试 HTML 页 |

实时文件清单与用例数以 `.venv/bin/python -m pytest --collect-only -q` 输出为准，文档不再维护易漂移的逐文件清单与硬编码总数。

### 已覆盖的功能模块

#### ✅ 核心功能
- 用户认证（登录、登出、密码修改）
- 文章管理（CRUD、发布、编辑、删除）
- 分类和标签管理
- 评论系统
- 全文搜索

#### ✅ 新增功能测试
- **草稿同步** - 多设备自动保存、冲突检测
- **知识库** - 卡片管理、目录树、文档 CRUD、拖拽排序、编辑器 API
- **浏览器扩展API** - 卡片提交、标注同步
- **AI辅助** - 标签生成、智能合并、内容续写、整理建议
- **图片优化** - 多尺寸生成、WebP 转换、HEIC 支持、清理工具
- **批量操作** - 批量更新分类、删除、发布、添加标签
- **导入导出** - JSON/Markdown 格式
- **用户管理** - CRUD、角色管理
- **Passkey / WebAuthn** - 注册、认证
- **安全** - CSRF、XSS、速率限制、CSP

## 🚀 运行测试

### 基础命令

```bash
# 运行所有测试
make test

# 运行特定测试文件
pytest tests/routes/test_drafts.py -v
pytest tests/knowledge/test_knowledge_base.py -v
pytest tests/routes/test_admin_features.py -v

# 运行关键快速检查
make check

# 只跑纯单元测试（不依赖 DB/Flask client fixture）/ 集成测试（使用 DB/Flask fixture 或显式 integration 标记）
make test-unit
make test-integration

# 查看测试覆盖率（含 40% 门槛，报告在 htmlcov/）
make coverage

# 浏览器端到端测试（自动启动临时服务 + Headless Chrome，默认不在 make check 中运行）
make test-e2e
```

### 浏览器 E2E 测试

`tests/e2e/` 下的用例默认跳过，只有设置 `E2E=1` 时才会启动独立的 Flask 服务和 Headless Chrome：

```bash
E2E=1 pytest tests/e2e -v
E2E=1 pytest tests/e2e/test_admin_posts.py -v

# 未自动找到 Chrome 时显式指定
E2E_CHROME_BIN=/path/to/chrome E2E=1 pytest tests/e2e -v
```

覆盖范围：公开站点与搜索分页、登录/登出、后台文章全生命周期、评论审核、知识库浏览与 BlockNote 编辑器（建文档、真实防抖自动保存、图片上传与详情渲染、AI 面板契约）、扩展 API（新前缀与 legacy 别名一致性）、速记与旧路径重定向、移动端会话与 API Key 上传、关键页面静态/Vite 资源加载、回顾与个人功能、PWA 与健康检查。原根目录手动 BlockNote 冒烟脚本已收编进 `tests/e2e/test_kb_editor_workflows.py` 自动执行。

E2E 已在 CI 中通过 `E2E=1 pytest tests/e2e` 执行（需要 Chrome）；本地未设置 `E2E=1` 时会自动跳过。

### schema 快照

`tests/schema_snapshot.json` 记录 `init_db + 全部迁移` 后的表/索引结构，`tests/migrations/test_schema_snapshot.py` 会与之逐项比对。新增或修改迁移后必须重新生成，否则 CI 会失败：

```bash
.venv/bin/python scripts/generate_schema_snapshot.py
```

## 按类型运行

```bash
# 只运行单元测试（等价于 make test-unit）
pytest tests/ -v -m "not integration and not e2e"

# 只运行集成测试（线程、异步、持久化队列等；等价于 make test-integration）
pytest tests/ -q -m "integration and not e2e"

# 只运行浏览器 E2E（等价于 make test-e2e）
E2E=1 pytest tests/e2e -v

# 排除慢速测试
pytest tests/ -v -m "not slow"

# 只运行图片相关测试
pytest tests/ -v -k "image"
```

### 详细输出

```bash
# 显示详细输出
pytest tests/ -v -s

# 显示测试的打印输出
pytest tests/ -v -s --capture=no

# 显示最慢的10个测试
pytest tests/ --durations=10
```

## 📝 测试组织

### Pytest Marks

```python
@pytest.mark.unit          # 单元测试
@pytest.mark.integration    # 集成测试
@pytest.mark.slow          # 慢速测试
```

### Fixtures

**测试客户端与认证**:
- `client` - Flask 测试客户端
- `csrf_client` - 已注入 CSRF token 的测试客户端
- `limited_client` - 用于测试速率限制的客户端
- `test_admin_user` - 管理员用户
- `test_user` - 普通用户

**数据库与数据**:
- `init_database` / `temp_db` - 临时数据库
- `test_post` - 测试文章
- `test_category` - 测试分类
- `test_tag` - 测试标签

## 🎯 测试最佳实践

1. **隔离性**: 每个测试独立运行，不依赖其他测试
2. **可重复性**: 测试结果应该可重复
3. **快速性**: 单元测试应该快速运行
4. **清晰性**: 测试名称清晰描述测试内容

## 📈 覆盖率目标

- **门禁门槛**：`make coverage` 使用 `--cov=backend --cov-branch --cov-fail-under=40`（低于 40% 即失败）。
- **目标**：保持不低于门禁线，并随着新功能与重构逐步提升核心模块覆盖。

## 🔧 故障排查

### 测试失败时

```bash
# 查看详细错误
pytest tests/ -v --tb=long

# 只运行失败的测试
pytest tests/ --lf

# 进入调试模式
pytest tests/ --pdb
```

### 数据库问题

```bash
# 清理测试数据库
rm -f tests/*.db

# 重新初始化
python -c "from backend.app import app; from backend.models import init_db; init_db()"
```

### 依赖问题

```bash
# 重新安装测试依赖
pip install -r requirements-dev.txt

# 检查pytest版本
pip list | grep pytest
```

## 📚 相关文档

- [pytest文档](https://docs.pytest.org/)
- [Flask测试文档](https://flask.palletsprojects.com/)
- [项目API文档](../architecture/api-reference.md)
