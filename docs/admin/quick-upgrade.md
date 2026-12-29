# 🚀 快速升级与启动速查

> 这是**一页式速查卡**，适合已经熟悉部署的人快速抄命令。第一次完整部署请看 [部署指南](deployment.md)，迁移与智能体定时任务细节看 [升级指南](upgrade.md) 和 [个人智能体运维手册](personal-agent-ops.md)。

## 环境准备

```bash
git clone https://github.com/lbxxgn/my-blog.git
cd my-blog
cp .env.example .env
# 编辑 .env 设置管理员密码和 SECRET_KEY
pip install -r requirements.txt
```

## 构建新版知识库编辑器

首次运行或前端源码变更后需要构建（需要 Node.js 22+，见 `.nvmrc`）：

```bash
# 方式一：脚本（依赖变化时才重新 npm ci）
./scripts/build-frontend.sh

# 方式二：手动
cd frontend && npm ci && npm run build && cd ..
```

构建产物输出到 `static/frontend/`（不入库，必须构建），Flask 通过 `backend/app.py` 中的 `vite_asset()` 读取 `static/frontend/.vite/manifest.json`。

## 一行命令升级

```bash
chmod +x scripts/*.sh
git pull origin main          # 升级脚本本身不执行 git pull
./scripts/upgrade.sh && ./scripts/verify_upgrade.sh
```

## 分步升级

```bash
# 1️⃣ 赋予权限
chmod +x scripts/*.sh

# 2️⃣ 拉取代码并执行升级（脚本不做 git pull）
git pull origin main
./scripts/upgrade.sh

# 3️⃣ 验证结果
./scripts/verify_upgrade.sh
```

## 如果失败，回滚

```bash
# 查看备份
ls -lt backups/

# 回滚
./scripts/rollback.sh backups/upgrade_<TIMESTAMP>
```

## 启动服务

```bash
./scripts/start.sh
# 或直接运行
python backend/app.py
```

## 快速检查

```bash
# 应用状态
lsof -ti:5001

# 查看日志
tail -f logs/app.log logs/error.log

# 访问测试
curl http://127.0.0.1:5001
```

## 访问地址

- 首页: http://127.0.0.1:5001
- 登录: http://127.0.0.1:5001/login
- 管理后台: http://127.0.0.1:5001/admin
- 新版知识库: http://127.0.0.1:5001/knowledge

## 新功能测试

| 功能 | 测试方法 | 预期结果 |
|------|----------|----------|
| ⌨️ 快捷键 | 按 `Ctrl+N` | 跳转新建文章 |
| 🍞 面包屑 | 访问文章页 | 显示: 首页 > 分类 > 标题 |
| 💾 草稿 | 登录后编辑 | 30 秒自动保存 |
| 🖼️ 图片优化 | 上传图片 | 生成多个尺寸 |
| 🔍 资源版本 | 查看页面源 | CSS/JS 带版本参数 |
| 📝 KB 编辑器 | 访问 `/knowledge` | 加载 React 编辑器并可新建文档 |

### 知识库编辑器冒烟测试

```bash
# API 测试
pytest tests/knowledge/test_editor_api.py -v

# E2E 测试（需要 Chrome，默认跳过）
make test-e2e
# 或完整 pytest E2E 套件
E2E=1 pytest tests/e2e -v
# 手动冒烟脚本（需先启动 Flask）
E2E=1 .venv/bin/python -m pytest tests/e2e/test_knowledge_base.py tests/e2e/test_kb_editor_workflows.py -q
```

## 文件清单

```
✓ scripts/start.sh          - 启动脚本
✓ scripts/upgrade.sh        - 升级脚本
✓ scripts/rollback.sh       - 回滚脚本
✓ scripts/verify_upgrade.sh - 验证脚本
✓ scripts/install-service.sh - systemd 服务安装
✓ scripts/generate_manifest.py - 静态资源清单生成
```

## 常见问题

**Q: 升级失败？**
```bash
# 检查日志
tail -50 logs/error.log

# 重试升级
./scripts/upgrade.sh
```

**Q: 静态资源 404？**
```bash
# 重新生成 manifest
python3 scripts/generate_manifest.py

# 重启应用（使用 systemd 部署时不要用 kill -9 杀端口进程，以免与自动重启机制冲突）
systemctl restart simple-blog
```

**Q: 新版知识库编辑器空白？**
```bash
# 重新构建前端
cd frontend && npm ci && npm run build && cd ..
# 确认 static/frontend/.vite/manifest.json 存在
ls static/frontend/.vite/manifest.json
```

**Q: 应用无法启动？**
```bash
# 检查端口
lsof -ti:5001

# 检查 Python
python3 --version

# 检查依赖
source .venv/bin/activate
pip list
```

## 获取帮助

```bash
# 运行详细验证
./scripts/verify_upgrade.sh

# 查看完整文档索引
cat docs/README.md
```

---

**升级愉快！** 🎉
