# 测试文档

> **测试体系现状（2026-12 补充）**：下方历史文件清单保留用于按功能模块查找测试文件。当前测试体系由四部分组成：
>
> 1. **pytest 后端单元与集成测试**：`1500+` 项（非 e2e），使用 `tests/conftest.py` 的 `temp_db` 隔离临时库（session 级 `schema_template` 由 `init_db() + 全部迁移` 生成，每用例复制成新 SQLite 文件，**绝不触碰 `db/` 真实数据库**）。
> 2. **真实 Chrome 浏览器 E2E**：`tests/e2e/` 共 **26 项**，不依赖 Playwright 库，直接用 `tests/e2e/harness.py` 通过 Chrome DevTools Protocol（CDP）驱动本机 Chrome/Chromium。默认 skip，需显式 `E2E=1` 运行。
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

> **本机代理 Fake-IP 注意事项**：若开发机开了 TUN 代理把外部域名解析到 `198.18.x.x`（保留段 IP），涉及 `validate_ai_base_url` 校验外部域名的少数测试（如 `test_ai_providers.py` 中默认 OpenAI Base URL 校验、`test_embeddings_client.py` 默认 Base URL 校验）会在本机因「解析到保留/内网地址」抛 `UnsafeBaseUrlError`；GitHub Actions 公网 DNS 下这些测试正常 PASS。可用 `--deselect` 在本机排查其他功能时跳过它们。

---

## 📊 测试覆盖情况

### 现有测试文件

| 文件 | 描述 |
|------|------|
| `conftest.py` | pytest 配置、临时数据库与共享 fixtures |
| `schema_snapshot_utils.py` | schema 快照导出工具 |
| `test_admin_backup_routes.py` | 备份页/恢复端点分支 |
| `test_admin_batch_routes.py` | 批量操作校验与异常分支 |
| `test_admin_features.py` | 管理后台功能 |
| `test_admin_import_export.py` | 导入压缩包路径安全 |
| `test_admin_import_export_routes.py` | 导入导出端点（JSON/ZIP/图片） |
| `test_admin_media.py` | 媒体库与图片上传接口 |
| `test_admin_taxonomy.py` | 分类与标签管理 |
| `test_ai_catalog.py` | AI 提供商与模型目录 |
| `test_ai_config_routes.py` | AI 配置页/连通性测试/重建向量 |
| `test_ai_provider_configs.py` | 用户多供应商 AI 配置：多配置保存/切换/编辑/删除/测试、越权保护、目录删除保护与迁移 029 |
| `test_ai_generation_routes.py` | AI 生成端点（标签/摘要/标题/续写） |
| `test_ai_mentor_restructure.py` | AI 导师重构 |
| `test_ai_merger.py` | AI 卡片合并 |
| `test_ai_organize_routes.py` | AI 内容整理/重构 |
| `test_ai_providers.py` | AI 客户端、成本与提示词 |
| `test_ai_title_generation.py` | AI 标题生成（持久化任务队列） |
| `test_api_misc_routes.py` | 分享二维码、原图查找、搜索兜底 |
| `test_app_factory.py` | create_app 工厂与配置隔离 |
| `test_asset_versioning.py` | 模板静态资源版本化检查 |
| `test_auth_decorators.py` | 权限装饰器（登录/角色/归属） |
| `test_backup.py` | 备份与恢复 |
| `test_backup_service_edge.py` | 备份服务结构校验/调度/回滚 |
| `test_blog_feed_routes.py` | 首页/归档/分类/标签分页 |
| `test_blog_post_detail_routes.py` | 详情页权限、评论与沉淀 |
| `test_bootstrap.py` | 应用启动与初始化顺序 |
| `test_bootstrap_admin_cli.py` | 管理员密码策略与 CLI |
| `test_bootstrap_assets.py` | 静态缓存头、Vite manifest、启动恢复 |
| `test_bugfix_p3.py` | P3 审计遗留回归：队列竞态、复合游标、删除清理、媒体库优化图清理、私有文章计数 |
| `test_companion.py` | 伴侣基础设置、记忆、单篇与连续对话、月度回顾 |
| `test_companion_phase2.py` | 伴侣第二阶段（连续对话来源、记忆事件、月度回顾） |
| `test_companion_phase3.py` | 伴侣完整自我画像与决策卡闭环 |
| `test_companion_understanding.py` | 深度理解引擎：观察、反证假设、正式断言与回填 |
| `test_companion_living_map.py` | 相处规则、误读笔记、长期问题、盲评与主动回看 |
| `test_companion_voice.py` | 自然人格多轮结构、思考强度透传、专用模型覆盖 |
| `test_companion_agentic_memory.py` | Agentic 记忆工具、混合召回、反思审计与「太套路」重写 |
| `test_companion_memory_evolution.py` | 记忆自进化：效用计数、时序替代、Dreaming 整理与回滚 |
| `test_db_check.py` | 数据库完整性检查 |
| `test_drafts.py` | 草稿同步 |
| `test_drafts_routes_edge.py` | 草稿 API 失败分支 |
| `test_editor_content_formats.py` | 编辑器内容格式 |
| `test_embeddings.py` | Embedding / 语义搜索 |
| `test_embeddings_client.py` | Embedding 配置与客户端 |
| `test_hdr_images.py` | HDR 图片检测 |
| `test_image_cleanup_tool.py` | 图片清理工具 |
| `test_image_cleanup_utils.py` | 图片 URL 检查与清理工具函数 |
| `test_image_edge_cases.py` | 图片边界情况 |
| `test_image_optimization_task.py` | 图片优化后台任务（成功/失败/异常） |
| `test_image_path_lookup.py` | 原图 → 优化图 URL 查找 |
| `test_image_processing.py` | 图片处理与优化 |
| `test_import_blog.py` | 博客导入 |
| `test_import_posts.py` | 文章导入 |
| `test_kb_editor_api.py` | 知识库编辑器后端 API（图片上传、自动保存、目录排序） |
| `test_knowledge_base.py` | 知识库 |
| `test_knowledge_base_cards.py` | 孵化箱卡片与 AI 合并 |
| `test_knowledge_routes.py` | 知识库空间与文档管理 |
| `test_logging_setup.py` | 日志文件与测试隔离 |
| `test_markdown_renderer.py` | Markdown 渲染与 HTML 清洗 |
| `test_migrate_content_format.py` | 迁移 011（内容格式纠偏） |
| `test_migrations_runner.py` | 版本化迁移运行器 |
| `test_models.py` | 核心数据模型 |
| `test_models_edge_cases.py` | 模型边界情况 |
| `test_p0_hardening.py` | P0 安全/体验修复回归 |
| `test_p1_batch.py` | P1 批量修复回归 |
| `test_p1_features.py` | P1 功能（定时发布/软删除/修订等） |
| `test_pwa.py` | PWA / Service Worker / iOS 图标 / 卡片 API |
| `test_review.py` | 回顾页 / 每周回顾 |
| `test_rollback_migrations.py` | 迁移回滚与状态命令 |
| `test_routes.py` | 路由行为 |
| `test_routes_edge_cases.py` | 路由边界情况 |
| `test_schema_snapshot.py` | schema 快照与迁移一致性 |
| `test_search_api.py` | 搜索 API |
| `test_secret_box.py` | 敏感配置加密（API Key） |
| `test_security.py` | 安全（CSRF、XSS、速率限制、CSP、Cookie） |
| `test_security_p0.py` | P0 安全修复回归 |
| `test_site_icon.py` | 站点图标 |
| `test_sqlite_schema.py` | SQLite schema 幂等变更助手 |
| `test_task_queue.py` | 持久化后台任务队列（入队/领取/重试） |
| `test_template_helpers.py` | 静态资源模板助手 |
| `test_timezone_utils.py` | 时区工具 |
| `test_url_guard.py` | AI Base URL 的 SSRF 防护 |
| `e2e_kb_editor.py` | 知识库编辑器冒烟脚本（CDP + Chrome，手动运行） |
| `e2e/conftest.py` | 临时数据库 + 独立 Flask 服务 + Headless Chrome fixtures |
| `e2e/_server.py` | 独立测试服务启动辅助 |
| `e2e/harness.py` | CDP 封装（导航、填表、点击、fetch 断言） |
| `e2e/test_public_site.py` | 首页、文章详情、搜索、分类/标签/归档、公开 API |
| `e2e/test_auth.py` | 登录、登出、受保护页面跳转 |
| `e2e/test_admin_posts.py` | 文章创建/发布/编辑/草稿/下架/回收站恢复 |
| `e2e/test_comments.py` | 评论提交与后台审核 |
| `e2e/test_knowledge_base.py` | 知识库浏览/搜索、BlockNote 建文档、自动保存 |
| `e2e/test_personal_features.py` | 回顾页、统一搜索、快速笔记与卡片 API |
| `e2e/test_pwa_and_health.py` | 健康检查、manifest、Service Worker、404（共 26 个用例，默认跳过） |

**当前测试总数**: 1504 个非 e2e 单元/集成测试，外加 26 个浏览器 E2E 用例；`pytest --collect-only -q` 共收集 **1530** 个 pytest 用例（后续新增用例会变化，以实时输出为准）。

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
pytest tests/test_drafts.py -v
pytest tests/test_knowledge_base.py -v
pytest tests/test_admin_features.py -v

# 运行关键快速检查
make check

# 只跑单元测试 / 只跑集成（线程、异步等）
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

覆盖范围：公开站点与搜索、登录/登出、后台文章创建/发布/编辑/草稿/下架/回收站恢复、评论提交与审核、知识库浏览/搜索/BlockNote 编辑器建文档/自动保存、回顾页与个人 API、PWA 与健康检查。

E2E 已在 CI 中通过 `E2E=1 pytest tests/e2e` 执行（需要 Chrome）；本地未设置 `E2E=1` 时会自动跳过。

### schema 快照

`tests/schema_snapshot.json` 记录 `init_db + 全部迁移` 后的表/索引结构，`tests/test_schema_snapshot.py` 会与之逐项比对。新增或修改迁移后必须重新生成，否则 CI 会失败：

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

- **总体覆盖率**: 当前约 86%，目标 80%+
- **核心模块**: 目标 90%+
- **新增功能**: 目标 85%+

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
