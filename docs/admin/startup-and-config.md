# Simple Blog 启动指南

**版本**: 3.2（2026-12 更新环境变量与后台线程说明）
**Python 要求**: 3.11+（推荐）
**前端构建要求**: Node.js 22+（`.nvmrc`，知识库 React 编辑器需要）

---

## 现行补充：完整环境变量与后台线程开关

下面这份表与仓库根目录 `.env.example` 及 `backend/app.py` 对齐，作为后文详细说明的补充速查：

| 环境变量 | 默认值 | 作用说明 |
|---|---|---|
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | `admin` / 无 | 首次初始化管理员账号密码；建库后改密码请走后台或改密页，改 `.env` 不覆盖已有账号 |
| `SECRET_KEY` | 无（生产必须设置强随机值） | Flask Session 签名密钥，生产必须更换 |
| `DEBUG` | `False` | 生产必须为 `False`；开启 DEBUG 时 Flask reloader 父进程不起后台线程 |
| `PORT` / `HOST` | `5001` / `0.0.0.0` | 仅 `python backend/app.py` 直接启动生效；gunicorn 用 `--bind` 控制 |
| `DATABASE_URL` | `sqlite:///db/simple_blog.db` | SQLite 路径（所有进程/cron 应指向同一绝对路径或一致的相对目录） |
| `AUTO_MIGRATE` | 非 DEBUG 默认 `True` | 启动时自动执行未应用的数据库迁移 |
| `BACKGROUND_WORKERS_DISABLED` | 未设置（即启动） | 设为 `1` 关闭全部内嵌后台线程（任务队列 worker、自动备份、智能体调度器）；外部 cron 模式使用 |
| `AGENT_SCHEDULER_ENABLED` | `1` | 仅控制智能体定时调度线程（提醒/简报/周期任务/主动接话）；设 `0` 关闭它而保留任务队列 worker |
| `FORCE_HTTPS` | `False` | 通过 HTTPS 访问时设为 `True`（Secure Cookie 与部分安全上下文） |
| `TRUST_PROXY_HEADERS` | `False` | 在 Nginx 等反代后设为 `True` 恢复真实 IP/协议；应用端口不可直接暴露公网 |
| `PASSKEY_RP_NAME` / `PASSKEY_RP_ID` / `PASSKEY_ALLOWED_ORIGINS` | 自动推导 | Passkey 域名配置（RP ID 不能是 IP） |
| `REMEMBER_DEVICE_DAYS` | `90` | 受信任设备保持登录天数 |
| `AI_DEFAULT_PROVIDER` / `AI_DEFAULT_MODEL` | `dashscope` / `qwen-turbo` | 仅用户未在后台单独配置时使用的全局兜底默认值；API Key 仍在 `/admin/ai/configure` 填 |
| `AI_REQUEST_TIMEOUT` / `AI_REQUEST_MAX_RETRIES` | `60` / `1` | 模型 HTTP 请求超时秒数与最大重试次数 |
| `AI_ALLOW_PRIVATE_BASE_URLS` | `False` | 是否允许模型 Base URL 指向私网/回环（自建本地模型用；防 SSRF） |
| `MAX_IMAGE_BYTES` / `MAX_IMAGE_DIMENSION` | 50MB / 8192px | 单图上传字节上限与最大边长（防解压炸弹）；全局请求上限另为 100MB |
| `IMAGE_OPTIMIZATION_WORKERS` | `4` | 图片压缩/多尺寸生成线程池大小（1～16） |
| `BACKUP_SCHEDULE_ENABLED` / `BACKUP_INTERVAL_DAYS` / `BACKUP_RETENTION_COUNT` | `True` / `7` / `5` | 自动全量备份开关、间隔天数、保留份数 |
| `BACKUP_SCHEDULER_CHECK_MINUTES` / `BACKUP_DIR` / `BACKUP_MAX_RESTORE_MB` | `60` / `backups/` / `4096` | 备份检查周期、目录与恢复大小上限 |
| `BACKUP_RESTART_COMMAND` | 空 | 恢复备份后执行的自动重启命令（如 `systemctl restart simple-blog`） |
| `EXPORT_DIR` / `LOG_DIR` / `LOG_CLEANUP_ON_STARTUP` | `exports/` / `logs/` / `True` | 导出目录、日志目录与启动时旧日志清理 |

---

## 快速启动

### 1. 环境准备

#### 检查 Python 版本
```bash
python3 --version
# 推荐使用 Python 3.11 或更高版本
```

#### 安装依赖
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

所需依赖（详见 `requirements.txt`）：
- Flask 3.x
- Flask-WTF
- Flask-Limiter
- Flask-Caching
- bleach[css]
- markdown2
- Pillow 13+ / pillow-heif
- numpy
- cryptography
- python-dotenv
- webauthn
- gunicorn（Linux 生产环境）

### 2. 设置环境变量

**必须设置的环境变量**：

```bash
export ADMIN_USERNAME="admin"           # 管理员用户名
export ADMIN_PASSWORD="<至少12位，含大小写字母和数字>"   # 管理员密码（强制至少 12 位）
```

> 当前系统强制密码最小长度为 **12 位**，且必须包含大写字母、小写字母和数字。

**可选环境变量**：

```bash
export DEBUG="False"                    # 生产环境设置为 False
export PORT="5001"                      # 应用端口（默认 5001，避免与 macOS AirPlay 冲突）
export SITE_NAME="我的博客"             # 网站名称
export SITE_DESCRIPTION="一个简单的博客系统"  # 网站描述
export SITE_AUTHOR="管理员"             # 网站作者
export FORCE_HTTPS="False"              # 是否强制 HTTPS（有 SSL 证书时设为 True）

# Passkey / WebAuthn
export PASSKEY_RP_NAME="Simple Blog"
export PASSKEY_RP_ID="your-domain.com"
export PASSKEY_ALLOWED_ORIGINS="https://your-domain.com"

# 设备记住时长
export REMEMBER_DEVICE_DAYS="90"

# 静态资源
export USE_MINIFIED_ASSETS="True"
# export ASSET_BUILD_VERSION=""

# AI 默认配置
export AI_DEFAULT_PROVIDER="dashscope"
export AI_DEFAULT_MODEL="qwen-turbo"
export AI_RATE_LIMIT_PER_HOUR="10"
export AI_CONTENT_MAX_LENGTH="500"
```

完整环境变量请参见 `.env.example`。

### 3. 初始化数据库

```bash
# 创建基础表并应用全部迁移（基线 + 增量）
python3 -m backend.migrations

# 查看迁移状态
python3 -m backend.migrations status
```

### 4. 构建知识库编辑器前端

知识库编辑器基于 React + Vite，需要 Node.js 22+（见 `.nvmrc`）：

```bash
cd frontend
npm ci
npm run build
cd ..
```

也可直接运行 `./scripts/build-frontend.sh`（依赖变化时才重新安装，并校验 manifest）。构建产物输出到 `static/frontend/`（不入库），Nginx 需要直接服务该目录。

### 5. 启动应用

```bash
# 方式一：直接启动（开发环境）
cd /path/to/my-blog
python3 backend/app.py

# 方式二：后台运行（推荐开发/测试）
nohup python3 backend/app.py > logs/app.log 2>&1 &

# 方式三：使用环境变量启动
ADMIN_USERNAME="admin" ADMIN_PASSWORD="<强密码>" python3 backend/app.py

# 方式四：使用启动脚本
./scripts/start.sh
```

### 6. 访问应用

- **主页**: http://localhost:5001/
- **登录**: http://localhost:5001/login
- **管理后台**: http://localhost:5001/admin
- **知识库编辑**: http://localhost:5001/knowledge/doc/new

---

## 详细配置说明

### 端口配置

应用默认使用 **5001 端口**，避免与 macOS 系统的 AirPlay Receiver（占用 5000 端口）冲突。

如果需要修改端口：

```bash
export PORT="8000"  # 使用其他端口
python3 backend/app.py
```

### 数据库配置

数据库文件位置：`db/simple_blog.db`

首次启动（无论 `python3 backend/app.py` 还是生产推荐的 `gunicorn ... backend.app:app`）在非测试环境且数据库为空时会自动：
1. 应用数据库迁移、创建表结构
2. 使用 `.env` / 环境变量中的 `ADMIN_USERNAME`（默认 `admin`）和 `ADMIN_PASSWORD` 创建管理员账号（已有任意用户时绝不覆盖或重复创建；未设置 `ADMIN_PASSWORD` 时仅打印提示，也可手动运行 `flask --app backend.app init`）
3. 初始化全文搜索索引

完整迁移需手动执行（非 DEBUG 环境默认 `AUTO_MIGRATE=True`，会在启动时自动应用）：

```bash
python3 -m backend.migrations
python3 -m backend.migrations status  # 查看已应用版本
```

### 文件上传配置

- **上传目录**: `static/uploads/`
- **允许格式**: PNG, JPG, JPEG, GIF, WEBP, HEIC, HEIF
- **单次请求上限**: 100MB（全局 `MAX_CONTENT_LENGTH`）；图片上传单文件 50MB
- **图片尺寸**: 上传原图不压缩尺寸（校验上限 8192×8192、单文件 50MB；HEIC 转 JPEG，带 HDR 增益图时额外保留 HDR 母版）；后台异步生成多档 WebP（质量 85，只限宽按比例、不放大）：thumbnail 300×300、medium 720、large 1280、feed 1920

### 日志系统

日志文件位置：`logs/`

- `app.log` - 应用日志（保留 30 天）
- `login.log` - 登录日志（保留 180 天）
- `operation.log` - 操作日志（保留 180 天）
- `error.log` - 错误日志（保留 90 天）
- `sql.log` - SQL 查询日志（保留 7 天）

日志按天轮转为 `*.log.YYYY-MM-DD`；启动时自动清理过期文件，也可手动执行
`python -m flask --app backend/app.py prune-logs [--dry-run]`。保留天数可用
`LOG_RETENTION_<NAME>_DAYS` 环境变量覆盖，详见 `docs/architecture/overview.md` 与 `docs/architecture/data-model-and-migrations.md`。

---

## 生产环境部署

### 使用 Gunicorn（推荐）

```bash
# 安装 Gunicorn
pip install gunicorn

# 启动应用（首次空库启动会自动执行迁移，并在配置了 ADMIN_PASSWORD 时自动创建管理员）
gunicorn -w 1 --worker-class gthread --threads 32 -b 127.0.0.1:5001 backend.app:app
```

参数说明：
- `-w 1`: 1 个工作进程（SQLite 单写，建议单 worker；需要并发请迁移 PostgreSQL）
- `--worker-class gthread --threads 32`: 单进程内 32 个线程并发处理请求；应用内对 AI 流式连接默认限制全进程 16 路、单用户 4 路（可用 `MAX_CONCURRENT_AI_STREAMS` / `MAX_CONCURRENT_AI_STREAMS_PER_USER` 调整），为普通页面与 `/healthz` 预留线程余量
- `-b 127.0.0.1:5001`: 仅监听本机，远程通过 Nginx 转发；需直连时再改 `0.0.0.0`
- `backend.app:app`: 应用模块路径

> 后台线程（自动备份、任务队列 worker、智能体调度器）只在 Web 服务器进程（gunicorn、直接运行 `backend/app.py`）内启动；`flask routes` / `flask init` / `generate-api-key` 等 Flask CLI 与脚本导入不会启动后台线程，避免只读排障命令抢走生产队列任务。如使用 uWSGI / mod_wsgi 等非 gunicorn WSGI 容器，可显式设置 `START_BACKGROUND_WORKERS=1` 启用后台线程。

### 使用 systemd（Linux）

#### 方式一：使用安装脚本

```bash
sudo ./scripts/install-service.sh
```

#### 方式二：使用 Python 运行

1. **准备环境变量文件**
```bash
# 在项目目录创建 .env 文件
cd /path/to/my-blog
cp .env.example .env
vim .env  # 修改配置
```

2. **创建服务文件**
```bash
sudo vim /etc/systemd/system/simple-blog.service
```

配置示例：
```ini
[Unit]
Description=Simple Blog Flask Application
Documentation=https://github.com/lbxxgn/my-blog
After=network.target

[Service]
Type=simple
User=www-data
Group=www-data
WorkingDirectory=/path/to/my-blog
Environment="PATH=/usr/local/bin:/usr/bin:/bin"
Environment="FLASK_APP=backend.app"
Environment="FLASK_ENV=production"
Environment="PYTHONPATH=/path/to/my-blog"
Environment="PORT=5001"

# 从 .env 文件加载环境变量（重要！）
EnvironmentFile=-/path/to/my-blog/.env

ExecStart=/path/to/my-blog/.venv/bin/python /path/to/my-blog/backend/app.py
Restart=always
RestartSec=10
StartLimitInterval=60
StartLimitBurst=3

# 应用自身已写 logs/app.log 与 logs/error.log，这里交给 journald 避免重复
StandardOutput=journal
StandardError=journal

NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

> 仓库提供了示例 [`simple-blog.service.example`](../../deploy/systemd/simple-blog.service.example)，或使用 `scripts/install-service.sh` 交互式生成。

3. **启动和管理服务**
```bash
# 重新加载 systemd 配置
sudo systemctl daemon-reload

# 启动服务
sudo systemctl start simple-blog

# 设置开机自启
sudo systemctl enable simple-blog

# 查看服务状态
sudo systemctl status simple-blog

# 查看日志
sudo journalctl -u simple-blog -f

# 停止服务
sudo systemctl stop simple-blog

# 重启服务
sudo systemctl restart simple-blog
```

#### 方式二：使用 Gunicorn（推荐生产环境）

1. **安装 Gunicorn**
```bash
pip install gunicorn
```

2. **创建服务文件**
```bash
sudo vim /etc/systemd/system/simple-blog.service
```

配置示例：
```ini
[Unit]
Description=Simple Blog (Gunicorn)
After=network.target

[Service]
Type=simple
User=www-data
Group=www-data
WorkingDirectory=/path/to/my-blog
Environment="PATH=/path/to/my-blog/.venv/bin:/usr/local/bin:/usr/bin:/bin"
Environment="FLASK_APP=backend.app"
Environment="FLASK_ENV=production"

# 从 .env 文件加载环境变量
EnvironmentFile=-/path/to/my-blog/.env

ExecStart=/path/to/my-blog/.venv/bin/gunicorn \
    -w 1 \
    --worker-class gthread --threads 32 \
    -b 127.0.0.1:5001 \
    --error-logfile - \
    backend.app:app

Restart=always
RestartSec=10
StartLimitInterval=60
StartLimitBurst=3

NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

3. **启动服务**
```bash
sudo systemctl daemon-reload
sudo systemctl start simple-blog
sudo systemctl enable simple-blog
```

#### 服务管理常用命令

```bash
# 查看服务状态
sudo systemctl status simple-blog

# 实时查看日志
sudo journalctl -u simple-blog -f

# 查看最近 100 条日志
sudo journalctl -u simple-blog -n 100

# 重启服务
sudo systemctl restart simple-blog

# 停止服务
sudo systemctl stop simple-blog

# 禁用服务（开机不启动）
sudo systemctl disable simple-blog

# 重新加载配置（修改服务文件后）
sudo systemctl daemon-reload
```

### Nginx 反向代理配置

```nginx
server {
    listen 80;
    server_name your-domain.com;

    location / {
        proxy_pass http://127.0.0.1:5001;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    # 静态文件直接服务
    location /static/ {
        alias /path/to/my-blog/static/;
        expires 30d;
    }

    # 知识库编辑器前端（Vite 哈希资源）
    location /static/frontend/ {
        alias /path/to/my-blog/static/frontend/;
        expires 30d;
        add_header Cache-Control "public, immutable";
    }
}
```

---

## 故障排查

### 端口被占用

**错误信息**: `Address already in use`

**解决方法**:
```bash
# macOS 用户：5000 端口被 AirPlay 占用
# 使用 5001 端口（已默认配置）
export PORT="5001"

# 或者查找并停止占用进程
lsof -nP -iTCP:5001 | grep LISTEN
```

### 密码不满足要求

**错误信息**: `密码长度至少为10位` / `ADMIN_PASSWORD must be at least 12 characters long`

**解决方法**:
```bash
# 密码要求：
# - 新建用户：至少 10 位
# - 管理员 ADMIN_PASSWORD：至少 12 位
# - 包含大小写字母
# - 包含数字
# - 不能是常见弱密码或 .env.example 历史示例值

export ADMIN_PASSWORD="<至少12位强密码>"
```

### 数据库错误

**错误信息**: `sqlite3.OperationalError: no such table`

**解决方法**:
```bash
# 删除旧数据库并重新初始化（注意：会丢失数据）
rm db/simple_blog.db
python -c "from backend.app import app; from backend.models import init_db; init_db()"
```

### Python 3.13 兼容性

**问题**: Python 3.13 移除了 `imghdr` 模块

**解决方法**: 代码已修复，使用 Pillow 进行图片类型检测，无需额外操作。

---

## 开发环境设置

### 启用调试模式

```bash
export DEBUG="True"
python3 backend/app.py
```

调试模式提供：
- 详细错误信息
- 自动重载（代码修改后自动重启）
- Flask 调试工具

### 查看日志

```bash
# 实时查看应用日志
tail -f logs/app.log

# 查看错误日志
tail -f logs/error.log

# 查看登录日志
cat logs/login.log

# 查看操作日志
cat logs/operation.log

# 查看 SQL 日志
cat logs/sql.log
```

---

## 安全建议

### 生产环境必做

1. **设置强密码**
   ```bash
   export ADMIN_PASSWORD="<至少12位强密码>"
   ```

2. **关闭调试模式**
   ```bash
   export DEBUG="False"
   ```

3. **配置 HTTPS**
   - 使用 Let's Encrypt 免费证书
   - 设置 `FORCE_HTTPS="True"`

4. **设置防火墙**
   ```bash
   # 只允许必要的端口
   sudo ufw allow 80/tcp
   sudo ufw allow 443/tcp
   sudo ufw enable
   ```

5. **定期备份数据库**
   ```bash
   cp db/simple_blog.db backups/simple_blog-$(date +%Y%m%d_%H%M%S).db
   ```

6. **更新依赖**
   ```bash
   pip install --upgrade -r requirements.txt
   ```

---

## 性能优化

### 数据库优化

```bash
# 定期重建 FTS 索引
python3 -c "
from backend.models import get_db_connection
conn = get_db_connection()
conn.execute('INSERT INTO posts_fts(posts_fts) VALUES(\"rebuild\")')
conn.commit()
conn.close()
"
```

### 使用 Redis 缓存（可选）

```bash
# 安装 Redis
brew install redis  # macOS
sudo apt install redis-server  # Ubuntu

# 启动 Redis
redis-server

# 修改 Flask-Limiter 配置（在 app.py 中）
limiter = Limiter(
    app=app,
    key_func=get_remote_address,
    storage_uri="redis://localhost:6379",  # 使用 Redis
    strategy="fixed-window"
)
```

---

## 多用户管理

### 创建新用户

1. 登录管理员账号
2. 访问 http://localhost:5001/admin/users/new
3. 填写用户信息：
   - 用户名
   - 密码（至少 10 位，建议 12 位以上）
   - 显示名称
   - 角色（author/editor/admin）
   - 个人简介

### 角色权限

- **admin (管理员)**: 完全权限
  - 管理所有用户
  - 创建/编辑/删除所有文章
  - 管理评论

- **editor (编辑)**: 内容管理
  - 创建/编辑所有文章和评论
  - 不能删除文章
  - 不能管理用户

- **author (作者)**: 基本创作
  - 只能创建/编辑自己的文章
  - 不能删除文章
  - 不能管理用户

---

## 常用命令

```bash
# 启动应用
python3 backend/app.py

# 停止应用
# 按 Ctrl+C 或找到进程 ID 并 kill
ps aux | grep "python.*app.py"
kill <PID>

# 重启应用
kill <PID> && python3 backend/app.py

# 查看日志
tail -f logs/app.log

# 检查端口占用
lsof -nP -iTCP:5001 | grep LISTEN

# 测试 API
curl http://localhost:5001/api/posts

# 数据库一致性备份（WAL 模式下不要直接 cp）
./scripts/backup.sh

# 查看数据库内容
sqlite3 db/simple_blog.db "SELECT id, title, created_at FROM posts LIMIT 10;"

# 运行数据库迁移
python3 -m backend.migrations

# 生成静态资源 manifest
python3 scripts/generate_manifest.py

# 构建知识库编辑器前端
./scripts/build-frontend.sh
```

---

## AI 功能配置

系统集成了 AI 功能，支持多个 AI 提供商。配置方式有两种：

### 方式一：通过 Web 界面配置（推荐）

1. 启动应用并登录管理员账号
2. 访问 AI 设置页面：http://localhost:5001/admin/ai/configure
3. 选择 AI 提供商并配置 API 密钥
4. 测试连接
5. 保存设置

**支持的 AI 提供商：**

#### 1. 阿里百炼（通义千问）
- **模型**: qwen-flash, qwen-turbo, qwen-plus, qwen-max
- **成本**: ~¥0.0001-0.002/次
- **适用场景**: 中文内容，性价比高
- **密钥获取**: https://dashscope.console.aliyun.com/

#### 2. DeepSeek
- **模型**: deepseek-v4-flash, deepseek-v4-pro, deepseek-v4-flash-vision-exp（实验性，支持图片理解）
- **成本**: ~¥0.001-0.004/次（高峰时段价，空闲时段半价）
- **适用场景**: 中英文内容，推理任务
- **密钥获取**: https://platform.deepseek.com/

#### 3. 自定义（OpenAI 兼容）
- **模型**: 任意，需手动填写模型 ID
- **配置**: 除 API 密钥外，还需填写服务的 OpenAI 兼容 Base URL（如 `https://api.example.com/v1`）
- **适用场景**: 接入其他提供 OpenAI 兼容接口的服务

### 方式二：通过环境变量配置

编辑 `.env` 文件：

```bash
# AI 默认提供商和模型
AI_DEFAULT_PROVIDER=dashscope
AI_DEFAULT_MODEL=qwen-turbo

# 限流与长度限制
AI_RATE_LIMIT_PER_HOUR=10
AI_CONTENT_MAX_LENGTH=500
```

### AI 功能说明

**1. AI 标签生成**
- 在文章编辑器中点击 "AI 生成" 按钮
- 自动分析文章内容并生成 3-5 个相关标签
- 支持中英文内容识别

**2. AI 摘要生成**
- 在 AI 工具栏点击 "生成摘要" 按钮
- 生成 200 字以内的文章摘要
- 可选择添加到文章开头

**3. AI 相关文章推荐**
- 保存文章后点击 "推荐相关文章" 按钮
- 基于主题、技术栈、领域智能推荐
- 最多推荐 3 篇相关文章

**4. AI 内容续写**
- 在 AI 工具栏点击 "AI 续写" 按钮
- 保持原有写作风格续写约 500 字
- 需至少先写 100 字才能使用

### 查看 AI 使用情况

- 访问：http://localhost:5001/admin/ai/history
- 查看所有 AI 功能调用记录
- 查看 tokens 使用统计
- 查看费用统计（区分 CNY 和 USD）

### 成本优化建议

1. **中文内容优先使用国内模型**
   - 阿里百炼 qwen-flash：性价比高（¥0.00004/次）
   - DeepSeek deepseek-v4-flash：成本低（¥0.001/次）

2. **批量操作成本控制**
   - 使用阿里百炼 qwen-flash 或 DeepSeek 批量生成标签
   - 重要文章使用 qwen-max 或 deepseek-v4-pro

---

## 技术栈

- **后端**: Flask 3.1, Python 3.11+
- **数据库**: SQLite 3 + FTS5 全文搜索
- **前端**: 原生 JavaScript, CSS3, React + Vite（知识库编辑器）
- **Markdown**: markdown2
- **安全**: Flask-WTF (CSRF), bleach (XSS 防护), webauthn (Passkey)
- **图片处理**: Pillow

---

## 支持

如遇问题，请检查：

1. **日志文件**: `logs/` 目录
2. **环境变量**: 确认必需变量已设置
3. **端口占用**: 确认 5001 端口未被占用
4. **数据库权限**: 确认 `db/` 目录可写
5. **Python 版本**: 推荐 Python 3.11+
6. **前端构建**: 确认已运行 `./scripts/build-frontend.sh`

---

**祝使用愉快！** 🎉
