# Simple Blog

简洁、优雅的个人博客系统 + 知识库管理

## 快速开始

```bash
git clone https://github.com/lbxxgn/my-blog.git
cd my-blog
cp .env.example .env
# 编辑 .env，设置管理员密码和 SECRET_KEY
pip install -r requirements.txt

# 构建新版知识库编辑器（React + Vite，构建产物不入库）
./scripts/build-frontend.sh

# 启动服务
python backend/app.py
```

访问 http://localhost:5001，默认用户：admin

## 主要功能

### 博客功能
- **富文本编辑**：Quill 编辑器，支持粘贴保持格式
- **多用户系统**：支持 admin / editor / author 三种角色
- **分类和标签**：灵活的内容组织
- **评论系统**：支持评论管理
- **全文搜索**：SQLite FTS5 全文搜索
- **访问控制**：公开 / 登录用户 / 密码保护 / 私密
- **导入/导出**：文章数据的导入与导出

### 知识库
- **独立知识空间**（`/knowledge`）：目录树 + 文档，支持新版 React 编辑器
- **卡片管理**（`/knowledge_base`）：想法、孵化、草稿状态
- **时间线视图**：按时间查看所有内容
- **浏览器扩展采集**：一键采集网页内容
- **AI 辅助**：智能标签生成、内容合并、摘要与推荐

### AI 功能
- **标签生成**：自动为文章生成相关标签
- **摘要生成**：一键生成文章摘要
- **相关推荐**：基于内容推荐相关文章
- **内容续写/整理**：智能续写与内容组织
- **多提供商支持**：阿里百炼 / DeepSeek / 自定义 OpenAI 兼容

### 安全与体验
- **Passkey / WebAuthn**：Face ID / Touch ID 快捷登录
- **图片上传与优化**：上传后自动压缩、生成多尺寸、转换为 WebP
- **草稿同步**：多设备草稿自动保存与冲突检测
- **暗黑模式、响应式设计、代码复制、图片灯箱、键盘快捷键**

### 扩展与工具
- **浏览器扩展 / Safari 扩展**：网页内容采集
- **移动端蓝图**（`/mobile`）：移动端 API 支持
- **静态资源优化**：自动版本管理与压缩（`backend/utils/asset_version.py`）

> 📖 完整功能清单（含访问入口、快捷键、配置前置）见 [docs/features.md](docs/features.md)。

## 技术栈

- **后端**：Flask 3.1.3、Python 3.11+、SQLite 3 + FTS5、Jinja2
- **传统前端**：Vanilla JS + Quill 编辑器
- **新版知识库编辑器**：React 19.3 + Vite 8.1 + BlockNote 0.55 + Mantine 9
- **AI**：阿里百炼 / DeepSeek / 自定义 OpenAI 兼容（API Key 在后台「AI 设置」配置）
- **测试**：pytest + pytest-cov（1367 个单元/集成 + 26 个浏览器 E2E）

## 项目结构

```
my-blog/
├── backend/                    # 后端代码
│   ├── models/                 # 数据模型
│   ├── routes/                 # 路由蓝图模块
│   │   ├── auth.py             # auth_bp
│   │   ├── blog/               # blog_bp（feed / post_detail / search / mobile）
│   │   ├── admin/              # admin_bp + mobile_bp（posts/batch/media/taxonomy/comments/import_export/users/site）
│   │   ├── api.py              # api_bp (/api)
│   │   ├── ai/                 # ai_bp（config / generation / organize / mentor）
│   │   ├── knowledge_base.py   # knowledge_base_bp (/knowledge_base)
│   │   ├── knowledge.py        # knowledge_bp (/knowledge)
│   │   ├── drafts.py           # drafts_bp
│   │   ├── review.py           # review_bp (/review)
│   │   ├── companion/          # companion_bp（页面与设置 / 对话与记忆 / 深度理解 / 相处规则 / 决策回顾）
│   │   └── legacy.py           # legacy_bp（旧客户端路径兼容）
│   ├── services/               # 服务层（备份、持久化任务队列、每周回顾、伴侣）
│   ├── tasks/                  # 后台任务（图片优化、Embedding、伴侣理解）
│   ├── ai_services/            # AI 服务
│   ├── utils/                  # 工具模块
│   │   └── asset_version.py    # 静态资源版本管理
│   ├── auth_decorators.py      # 认证装饰器
│   └── app.py                  # 应用入口
├── frontend/                   # React 知识库编辑器源码
├── static/                     # 静态资源
│   ├── css/                    # 传统样式
│   ├── js/                     # 传统脚本
│   └── frontend/               # Vite 构建产物（不入库，npm run build 生成）
├── templates/                  # Jinja2 HTML 模板
├── extensions/                 # 浏览器与 Safari 扩展
│   ├── browser/                # Chrome / Chromium 扩展（共享代码权威源）
│   └── safari/                 # Safari 扩展
├── deploy/                     # 部署配置模板
│   ├── nginx/                  # Nginx 配置示例（HTTPS / 纯 HTTP / 自签证书）
│   └── systemd/                # systemd service 示例
├── scripts/                    # 运维脚本
│   ├── start.sh
│   ├── upgrade.sh
│   ├── rollback.sh
│   ├── verify_upgrade.sh
│   ├── install-service.sh
│   ├── setup-https-sslip.sh        # 无域名 HTTPS（Let's Encrypt，海外）
│   ├── setup-https-selfsigned.sh   # IP + 自签证书（大陆云）
│   ├── cleanup-https-sslip.sh      # 清理 Let's Encrypt 残留
│   ├── build-frontend.sh           # 构建 React 知识库编辑器
│   ├── generate_schema_snapshot.py # 更新 schema 快照
│   └── generate_manifest.py
├── tests/                      # 测试代码
│   ├── test_kb_editor_api.py
│   ├── e2e_kb_editor.py
│   └── ...
└── docs/                       # 文档
```

## 📚 文档

### 快速开始
- [快速启动](docs/startup.md) - 环境配置和启动
- [快速升级参考](docs/QUICKSTART.md) - 一行命令升级与启动
- [前端构建指南](docs/frontend-build.md) - React/Vite 知识库编辑器构建说明
- [知识库重构说明](docs/knowledge-base-refactor.md) - 新版独立知识空间介绍

### 部署运维
- [部署指南](docs/DEPLOYMENT.md) - 完整部署文档

### 更多文档
- [完整文档索引](docs/) - 所有文档的导航中心
- [交互与体验优化待办](docs/optimization-backlog.md) - P0/P1 修复记录与后续 P2 计划
- [工程化优化待办](docs/engineering-backlog-2026-11.md) - 安全/架构/测试/前端后续可选项
- [API 文档](docs/api-documentation.md) - REST API 参考
- [测试说明](docs/testing.md) - 测试运行方式与调试方法
- [归档报告](docs/archive/reports/) - 历史优化与验收记录

## 开发

```bash
# 完整检查（lint + 全部测试，与 CI 一致）
make check

# 运行全部测试
make test

# 只跑单元测试 / 集成测试（异步、队列等）
make test-unit
make test-integration

# 浏览器 E2E（需要本机 Chrome，默认跳过）
make test-e2e

# 构建前端（React 知识库编辑器，详见 docs/frontend-build.md）
cd frontend && npm run build

# 启动开发服务器
make run
```

## 部署

项目支持以下部署方式：

- **开发环境**：直接运行 `python backend/app.py`
- **生产环境**：使用 `scripts/install-service.sh` 安装 systemd 服务（参考 [部署指南](docs/DEPLOYMENT.md)）
- **Docker**：当前未提供 Docker 部署方案，请使用脚本或 systemd 方式部署

## 环境变量

主要环境变量（完整示例见 `.env.example`）：

```bash
# 管理员账号
ADMIN_USERNAME=admin
ADMIN_PASSWORD=<至少12位，含大小写字母和数字>

# 应用安全
SECRET_KEY=change-this-to-a-random-secret-key-in-production
DEBUG=False
PORT=5001
HOST=0.0.0.0              # 仅 python backend/app.py 直接启动时生效
FLASK_ENV=production
FORCE_HTTPS=False
AUTO_MIGRATE=True         # 非 DEBUG 默认开启；启动时自动应用待执行迁移
TRUST_PROXY_HEADERS=False # Nginx 反代后设为 True，限流/审计才能拿到真实 IP
# DATABASE_URL=sqlite:///db/simple_blog.db

# 网站信息
SITE_NAME=我的博客
SITE_DESCRIPTION=一个简单的博客系统
SITE_AUTHOR=管理员

# Passkey / WebAuthn
PASSKEY_RP_NAME=Simple Blog
PASSKEY_RP_ID=localhost
PASSKEY_ALLOWED_ORIGINS=http://localhost:5001,https://example.com
REMEMBER_DEVICE_DAYS=90

# AI 配置（可选）
# API Key 在后台「AI 设置」页按用户配置；下面是全局默认值与限流项
AI_DEFAULT_PROVIDER=dashscope
AI_DEFAULT_MODEL=qwen-turbo
AI_RATE_LIMIT_PER_HOUR=10
AI_CONTENT_MAX_LENGTH=500
AI_HISTORY_ENABLED=True
# AI_ALLOW_PRIVATE_BASE_URLS=False   # 仅自建本地模型时放开私网 Base URL

# 图片优化
IMAGE_OPTIMIZATION_WORKERS=4

# 静态资源
USE_MINIFIED_ASSETS=True
ASSET_BUILD_VERSION=1
```

## 许可证

MIT License

## 贡献

欢迎提交 Issue 和 Pull Request！

## 更新日志

### v2.3 (2026-06-28)
- 新增独立知识空间（`/knowledge`）：目录树 + 文档
- 新增 React 19 + Vite 8 + BlockNote 知识库编辑器
- 新增 Passkey / WebAuthn 快捷登录
- 新增 Safari 扩展
- 知识库与博客数据完全独立

### v2.2 (2026-03-13)
- 新增键盘快捷键系统
- 新增多设备草稿同步
- 新增图片自动优化
- 新增面包屑导航
- 新增静态资源自动版本管理

### v2.1 (2026-01-31)
- 新增知识库功能（卡片、时间线、孵化器）
- 新增浏览器扩展（网页内容采集）
- 新增 AI 辅助功能（标签生成、内容合并）
- 优化暗黑模式
- 改进用户体验（快速记事、草稿恢复）

### v2.0
- 富文本编辑器
- 多用户系统
- AI 标签生成
- 暗黑模式

### v1.0
- 基础博客功能
- 评论系统
- 全文搜索
