# 🚀 Simple Blog 部署指南

完整的部署和升级指南，涵盖 systemd 服务配置和远程服务器管理。

> **2026-12 现行版本部署必读补充**（下方详细步骤依然适用，先读完这 5 条可避开新功能最常见坑）：
> 1. **必须构建前端产物**：知识库 React 编辑器（BlockNote）构建产物 `static/frontend/` **不入 git**。代码部署/拉取后务必执行 `./scripts/build-frontend.sh`（需 Node 22+），生成 `static/frontend/.vite/manifest.json` 后知识库编辑器才能打开。
> 2. **数据库迁移**：代码已更新至迁移 **`039_agent_vision_copilot`**。非 DEBUG 环境默认 `AUTO_MIGRATE=True` 启动自动跑迁移；手动检查/执行：`.venv/bin/python -m backend.migrations status` 和 `.venv/bin/python -m backend.migrations`。生产操作前请先备份数据库。
> 3. **SQLite 分词器自动降级**：统一检索索引 `036` 自动检测 `trigram`，不支持时自动降级 `unicode61`（连 FTS5 都没有则退到 LIKE+向量），服务器 SQLite 老也能正常部署迁移。
> 4. **后台调度与 worker**：Web 进程默认内嵌启动任务队列 worker、自动备份检查线程与**智能体调度器**（每分钟扫描提醒、简报、自定义周期任务与低频主动接话）。若用外部 cron 跑 `scripts/agent_scheduler.py --once --drain`，请设置 `AGENT_SCHEDULER_ENABLED=0`（避免重复扫描，虽然任务本身有原子占位幂等保护）；`BACKGROUND_WORKERS_DISABLED=1` 会关闭全部内嵌后台线程。
> 5. **AI 密钥在数据库不在 `.env`**：模型 API Key 在后台 `/admin/ai/configure` 配置并加密存到数据库；定时任务要跑起来除了配置 AI，还要确认伴侣功能开关已在 `/admin/companion` 打开。
>
> 配套阅读：[个人智能体运维手册](personal-agent-ops.md)、[升级指南](upgrade.md)、[通用故障排查手册](troubleshooting.md)、[HTTPS 运维手册](https-self-signed.md)。

---

## 📑 目录

- [快速开始](#快速开始)
- [首次部署](#首次部署)
- [Systemd 服务管理](#systemd-服务管理)
- [远程服务器升级](#远程服务器升级)
- [故障排查](#故障排查)
- [安全配置](#安全配置)
- [备份与恢复](#备份与恢复)

---

## 🎯 快速开始

### 方法一：自动安装脚本（推荐）

```bash
# 克隆项目
git clone https://github.com/lbxxgn/my-blog.git
cd my-blog

# 先构建知识库编辑器前端（构建产物不入库）
./scripts/build-frontend.sh

# 运行自动安装（检测到缺失前端构建产物会提示）
sudo ./scripts/install-service.sh
```

### 方法二：手动安装

```bash
# 1. 创建环境变量
cp .env.example .env
vi .env  # 修改配置

# 2. 创建必要目录
mkdir -p logs db static/uploads backups

# 3. 安装依赖
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 4. 初始化数据库并应用全部迁移（基线 + 增量）
python3 -m backend.migrations

# 5. 构建知识库编辑器前端（需要 Node.js）
cd frontend && npm ci && npm run build && cd ..

# 6. 安装 systemd 服务
sudo ./scripts/install-service.sh
# 或者手动编写服务文件（见下文示例）
```

---

## 📦 首次部署

### 1. 系统要求

- **操作系统**: Linux (Ubuntu 20.04+, CentOS 8+, Debian 11+)
- **Python**: 3.11 或更高版本（推荐）
- **Node.js**: 22+（构建知识库编辑器前端需要，见 `.nvmrc`）
- **内存**: 至少 512MB RAM
- **磁盘**: 至少 1GB 可用空间

### 2. 环境配置

创建 `.env` 文件：

```bash
# 基础配置
DEBUG=False
PORT=5001
SECRET_KEY=your-random-secret-key-here

# 管理员账户
ADMIN_USERNAME=admin
ADMIN_PASSWORD=your-secure-password-here

# 数据库（可选，默认使用 SQLite）
# DATABASE_URL=sqlite:///db/simple_blog.db

# Passkey / WebAuthn 配置（需 HTTPS）
# 无域名时用 sslip.io 主机名：公网 IP 1.2.3.4 -> 1-2-3-4.sslip.io
PASSKEY_RP_NAME=Simple Blog
PASSKEY_RP_ID=your-domain.com
PASSKEY_ALLOWED_ORIGINS=https://your-domain.com

# 设备记住时长（天）
REMEMBER_DEVICE_DAYS=90

# 静态资源
USE_MINIFIED_ASSETS=True
ASSET_BUILD_VERSION=

# AI 功能（可选）
# 仅下面两个是环境变量；API Key 在后台「AI 设置」页配置
# AI_DEFAULT_PROVIDER=dashscope
# AI_DEFAULT_MODEL=qwen-turbo
# AI_RATE_LIMIT_PER_HOUR=10
# AI_CONTENT_MAX_LENGTH=500
```

完整环境变量请参见 `.env.example`。

### 3. 安装依赖

```bash
# 创建虚拟环境
python3 -m venv .venv
source .venv/bin/activate

# 安装 Python 依赖
pip install -r requirements.txt

# 初始化数据库并应用全部迁移（非 DEBUG 环境默认 AUTO_MIGRATE=True，也会自动执行）
python3 -m backend.migrations
```

### 4. 构建知识库编辑器前端

```bash
cd frontend
npm ci
npm run build
cd ..
```

构建产物输出到 `static/frontend/`（该目录已不再入库，部署/升级时必须执行构建），Nginx 需要直接服务该目录下的哈希资源（见 Nginx 配置示例）。

也可以使用统一脚本（依赖变化时才重新 `npm ci`，并校验 manifest 是否生成）：

```bash
./scripts/build-frontend.sh
```

如需在每次 `systemctl restart` 前自动构建，在服务文件中加入（注意 git pull 后仍建议先手动构建一次）：

```ini
ExecStartPre=/var/www/my-blog/scripts/build-frontend.sh
```

这样构建失败会阻止服务启动，避免带着旧前端继续运行。代价是启动依赖 npm，重启耗时增加约 1 秒（依赖未变时）。

### 5. Systemd 服务配置

推荐使用安装脚本自动生成服务文件：

```bash
sudo ./scripts/install-service.sh
```

如需手动编写，创建服务文件 `/etc/systemd/system/simple-blog.service`：

```ini
[Unit]
Description=Simple Blog Flask Application
After=network.target

[Service]
Type=simple
User=www-data
Group=www-data
WorkingDirectory=/var/www/my-blog
Environment="PATH=/usr/local/bin:/usr/bin:/bin"
Environment="FLASK_APP=backend.app"
Environment="FLASK_ENV=production"
Environment="PYTHONPATH=/var/www/my-blog"
Environment="PORT=5001"
EnvironmentFile=-/var/www/my-blog/.env

ExecStart=/var/www/my-blog/.venv/bin/gunicorn --workers 1 --worker-class gthread --threads 32 --bind 127.0.0.1:5001 backend.app:app

# 关于监听地址：
# - 默认 --bind 127.0.0.1:5001 只接受本机/nginx 转发，避免绕过 TLS 与安全头直连应用。
# - 如确实需要直接暴露 5001，可改为 0.0.0.0:5001 并放行防火墙/安全组。
# - 远程访问请通过 nginx 的 80/443 端口（可配 HTTPS）。
# - 开发服务器（python backend/app.py）同理：默认绑 0.0.0.0，
#   仅需本机访问时在 .env 中设置 HOST=127.0.0.1。

# 重启策略
Restart=always
RestartSec=10
StartLimitInterval=60
StartLimitBurst=3

# 日志配置：应用自身已写 logs/app.log 与 logs/error.log，这里交给 journald 避免重复
StandardOutput=journal
StandardError=journal

# 资源限制
LimitNOFILE=65536

# 安全选项
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

> **提示**：仓库提供了示例 [`simple-blog.service.example`](../../deploy/systemd/simple-blog.service.example)，可复制后按注释替换路径/用户后使用；也可用 `sudo ./scripts/install-service.sh` 交互式生成。默认示例以专用用户 `simpleblog` 运行，`install-service.sh` 默认以 `root` 运行，请统一成非 root 用户更安全。

安装并启动服务：

```bash
# 重载 systemd 配置
sudo systemctl daemon-reload

# 启用开机自启
sudo systemctl enable simple-blog

# 启动服务
sudo systemctl start simple-blog

# 查看状态
sudo systemctl status simple-blog
```

---

## 🔧 Systemd 服务管理

### 日常管理命令

```bash
# 启动服务
sudo systemctl start simple-blog

# 停止服务
sudo systemctl stop simple-blog

# 重启服务
sudo systemctl restart simple-blog

# 查看服务状态
sudo systemctl status simple-blog

# 重新加载配置（修改服务文件后）
sudo systemctl daemon-reload
sudo systemctl restart simple-blog
```

### 日志查看

```bash
# 实时查看 systemd 日志
sudo journalctl -u simple-blog -f

# 查看最近100条日志
sudo journalctl -u simple-blog -n 100

# 查看应用日志文件
tail -f logs/app.log

# 查看错误日志
tail -f logs/error.log

# 查看登录日志
tail -f logs/login.log

# 查看操作日志
tail -f logs/operation.log

# 健康检查（存活 / 就绪）
curl -fsS http://127.0.0.1:5001/healthz
curl -fsS http://127.0.0.1:5001/readyz

# 查看 SQL 日志
tail -f logs/sql.log
```

### 日志保留与清理

日志按天轮转为 `*.log.YYYY-MM-DD`，默认保留：`app.log` 30 天、`error.log` 90 天、`login.log`/`operation.log` 180 天、`sql.log` 7 天。

- 无需配置外部 logrotate：应用启动时会按策略清理一次，运行期间轮转处理器也会自动删除超额文件。
- 需要保留更久时，在 `.env` 中设置 `LOG_RETENTION_APP_DAYS`、`LOG_RETENTION_ERROR_DAYS`、`LOG_RETENTION_LOGIN_DAYS`、`LOG_RETENTION_OPERATION_DAYS`、`LOG_RETENTION_SQL_DAYS`。
- 手动清理：`python -m flask --app backend/app.py prune-logs --dry-run`（预览）/ 去掉 `--dry-run`（执行）；启动时不清理可设 `LOG_CLEANUP_ON_STARTUP=0`。
- 策略表以外的日志文件（如手动创建的 `dev-start.log`）不会被自动删除。

---

## 🔄 远程服务器升级

### SSH 登录服务器

```bash
ssh user@your-server-ip
# 或
ssh your-server-domain
```

### 进入项目目录

```bash
cd /var/www/my-blog
```

### 执行升级

#### 方法一：使用升级脚本

```bash
# 一键升级（脚本会自动备份、安装依赖、运行迁移、构建前端、重启服务）
# 注意：脚本不执行 git pull，需先手动拉取代码
git pull origin main
chmod +x scripts/*.sh
./scripts/upgrade.sh

# 验证结果
./scripts/verify_upgrade.sh
```

#### 方法二：手动升级步骤

```bash
# 1. 备份当前版本
BACKUP_DIR="backups/upgrade_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$BACKUP_DIR"
cp db/simple_blog.db "$BACKUP_DIR/"
cp .env "$BACKUP_DIR/"

# 2. 拉取最新代码
git fetch origin
git pull origin main

# 3. 更新依赖
source .venv/bin/activate
pip install -r requirements.txt

# 4. 运行数据库迁移（生产启动时 AUTO_MIGRATE=True 会自动执行；也可手动执行）
python3 -m backend.migrations
# 查看迁移状态
python3 -m backend.migrations status

# 5. 构建前端（如前端有更新）
cd frontend && npm ci && npm run build && cd ..

# 6. 重启服务
sudo systemctl restart simple-blog

# 7. 验证升级
curl http://localhost:5001
sudo systemctl status simple-blog
```

### 升级后验证

**基础检查**：

```bash
# 检查应用状态
curl -fsS http://127.0.0.1:5001/healthz
curl -fsS http://127.0.0.1:5001/readyz

# 检查进程
pgrep -af "gunicorn.*backend.app"

# 检查端口
lsof -i:5001
```

**功能验证**：

1. **首页**: http://your-server-ip:5001
   - 检查 CSS 是否正常加载
   - 查看页面源代码，CSS/JS 应该带版本参数

2. **文章页面**: http://your-server-ip:5001/post/1
   - 验证文章正常显示

3. **登录页面**: http://your-server-ip:5001/login
   - 测试登录功能
   - 验证草稿自动保存

4. **知识库编辑器**: http://your-server-ip:5001/knowledge/doc/new
   - 验证 React/Vite 前端资源正常加载

---

## 🔍 故障排查

### 服务无法启动

1. **检查日志**：
   ```bash
   sudo journalctl -u simple-blog -n 50
   cat logs/error.log
   cat logs/app.log
   ```

2. **检查配置**：
   ```bash
   # 验证 .env 文件
   ls -la .env

   # 验证 Python 和依赖
   python3 --version
   source .venv/bin/activate
   pip list | grep -i flask
   ```

3. **手动测试**：
   ```bash
   sudo systemctl stop simple-blog
   source .venv/bin/activate
   python3 backend/app.py
   ```

### 端口被占用

```bash
# 查看占用进程
lsof -i:5001
# 或
netstat -tlnp | grep 5001

# 修改端口
echo "PORT=5002" >> .env
sudo systemctl restart simple-blog
```

### 数据库迁移失败

```bash
# 检查数据库权限
ls -la db/simple_blog.db

# 手动检查表
sqlite3 db/simple_blog.db ".tables"

# 重新运行迁移（谨慎操作）
python3 -m backend.migrations
```

### Git pull 失败

```bash
# 暂存本地修改
git stash

# 拉取代码
git pull origin main

# 恢复修改（如需要）
git stash pop
```

### 静态资源 404

```bash
# 检查文件权限
chmod -R 755 static/

# 重新生成 manifest
python3 scripts/generate_manifest.py

# 重新构建前端（知识库编辑器）
cd frontend && npm ci && npm run build && cd ..

# 重启服务
sudo systemctl restart simple-blog
```

---

## 🔒 安全配置

### 1. 使用专用用户运行

```bash
# 创建低权限用户
sudo useradd -r -s /bin/false simpleblog

# 修改项目所有者（将 /var/www/my-blog 替换为实际路径）
sudo chown -R simpleblog:simpleblog /var/www/my-blog

# 修改服务文件中的用户
# User=simpleblog
# Group=simpleblog

sudo systemctl daemon-reload
sudo systemctl restart simple-blog
```

生产环境建议使用 `www-data` 或专用用户 `simpleblog`。

### 2. 配置防火墙

```bash
# UFW (Ubuntu)
sudo ufw allow 5001/tcp

# firewalld (CentOS)
sudo firewall-cmd --permanent --add-port=5001/tcp
sudo firewall-cmd --reload
```

### 3. 配置 HTTPS

使用 Nginx 反向代理：

```nginx
server {
    listen 80;
    server_name your-domain.com;
    return 301 https://$server_name$request_uri;
}

server {
    listen 443 ssl http2;
    server_name your-domain.com;

    ssl_certificate /etc/ssl/certs/blog.pem;
    ssl_certificate_key /etc/ssl/private/blog.key;

    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_ciphers HIGH:!aNULL:!MD5;

    location / {
        proxy_pass http://localhost:5001;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    # 静态资源（传统资源）
    location /static/ {
        alias /var/www/my-blog/static/;
        expires 30d;
    }

    # 知识库编辑器前端（Vite 哈希资源）
    location /static/frontend/ {
        alias /var/www/my-blog/static/frontend/;
        expires 30d;
        add_header Cache-Control "public, immutable";
    }
}
```

> 上方为最小示例。仓库 [`deploy/nginx/nginx.conf.example`](../../deploy/nginx/nginx.conf.example) 是一份完整生产配置，已包含 `client_max_body_size 100m`（对齐 `MAX_CONTENT_LENGTH` 图片上传限制）、AI 接口读写超时、gzip、安全头、upstream keepalive 等，并通过 `nginx -t` 语法校验。部署时以其为基础替换 `YOUR_HOST`、`/path/to/my-blog`、证书路径即可。

> **反向代理必备**：Nginx 后部署时请在 `.env` 设置 `TRUST_PROXY_HEADERS=True`，否则限流和审计日志拿到的都是 `127.0.0.1`。仅在应用端口不直接暴露公网时启用。

> 无域名 / 无证书、仅用公网 IP 通过 80 端口访问？用 [`nginx-http.conf.example`](../../deploy/nginx/nginx-http.conf.example)（最简 HTTP 版，已去 HTTPS/证书/gzip/安全头，只保留 mime 类型、100MB 上传、AI 超时）。注意 HTTP 下 Passkey 不可用。

> 大陆云服务器想用「IP + 自签证书」提供 HTTPS？用 [`nginx-ssl-selfsigned.conf.example`](../../deploy/nginx/nginx-ssl-selfsigned.conf.example)（`server_name _;` + 自签证书，见下方「方案 B」）。

#### 无域名 HTTPS（sslip.io + Let's Encrypt，免域名免备案）

不想买域名、也不想备案，但又需要 HTTPS（例如用 Passkey 登录）时，可以借助 [sslip.io](https://sslip.io)：它会把 `你的IP.sslip.io`（横线或点形式均可）自动解析到该 IP，于是能直接申请 Let's Encrypt 免费证书。

> ⚠️ **大陆云服务器（阿里云等）此方案不可用**：只要请求的 Host 头是域名（含 sslip.io），80/443 会被阿里云 ICP 备案拦截，返回 `403` + `Server: Beaver` + `Non-compliance ICP Filing` 页面；纯 IP 访问不受影响。部署前先自测：
> ```bash
> curl -i http://你的IP.sslip.io/.well-known/acme-challenge/test   # 403 被拦 / 200 可用
> ```
> 被拦的话请改用下方「方案 B：IP + 自签证书」，或海外服务器。

```bash
# 1. 确保公网 80 端口可达（阿里云安全组入方向 + 系统防火墙都放通）

# 2. 一键申请证书（自动探测公网 IP，签发到 /etc/letsencrypt/live/<ip>.sslip.io/）
sudo ./scripts/setup-https-sslip.sh
#    指定 IP / 邮箱 / 先用测试环境验证：
#    sudo PUBLIC_IP=1.2.3.4 EMAIL=me@example.com ./scripts/setup-https-sslip.sh
#    sudo STAGING=1 ./scripts/setup-https-sslip.sh
```

然后把 `deploy/nginx/nginx.conf.example` 的 `YOUR_HOST` 换成 `你的IP.sslip.io`，证书路径用脚本输出的 `/etc/letsencrypt/live/你的IP.sslip.io/...`，`.env` 对应改为：

> ⚠️ `server_name` 必须与脚本签发时用的主机名**完全一致**。脚本默认用横线形式（`1-2-3-4.sslip.io`），如果你写成点形式（`1.2.3.4.sslip.io`），请求会落到默认 server，ACME 校验会报 403/404。建议两种形式都写：`server_name 1-2-3-4.sslip.io 1.2.3.4.sslip.io;`

```ini
FORCE_HTTPS=True
PASSKEY_RP_ID=1-2-3-4.sslip.io
PASSKEY_ALLOWED_ORIGINS=https://1-2-3-4.sslip.io
```

访问地址变为 `https://你的IP.sslip.io`，浏览器显示有效证书，Passkey 可用，且**不涉及域名备案**。证书由 certbot 定时任务自动续期。

> **Alibaba Cloud Linux 3 / CentOS / RHEL 系注意事项**
> - 包管理器用 `dnf`；`certbot` 通常需先启用 EPEL（脚本已自动处理）。
> - 默认启用 **firewalld**：
>   ```bash
>   sudo firewall-cmd --permanent --add-service=http --add-service=https && sudo firewall-cmd --reload
>   ```
> - 默认开启 **SELinux（Enforcing）**，常见两个坑：
>   - Nginx 反向代理报 **502 / Permission denied** → 需放行网络连接：
>     ```bash
>     sudo setsebool -P httpd_can_network_connect 1
>     ```
>   - 静态文件 `/static/` 报 **403** → 重打标签：
>     ```bash
>     sudo chcon -R -t httpd_sys_content_t /path/to/my-blog/static
>     ```
>   - ACME 校验文件同理（certbot 报 `403`）：
>     ```bash
>     sudo dnf install -y policycoreutils-python-utils
>     sudo semanage fcontext -a -t httpd_sys_content_t "/var/www/letsencrypt(/.*)?"
>     sudo restorecon -Rv /var/www/letsencrypt
>     # 自测：curl -i http://127.0.0.1/.well-known/acme-challenge/test 期望 200
>     ```
>     也可改用已放行的目录做 webroot：`sudo WEBROOT=/usr/share/nginx/html ./scripts/setup-https-sslip.sh`（同时把 Nginx 的 ACME `root` 改成一致）。
>     `scripts/setup-https-sslip.sh` 会尝试自动设置上下文。
>
> 以上命令在 `scripts/setup-https-sslip.sh` 结束时也会按需提示。

#### 方案 B：IP + 自签证书（大陆云服务器推荐）

如果服务器在大陆（阿里云等），用域名会被 ICP 备案拦截，此时用「公网 IP + 自签证书」提供 HTTPS，纯 IP 访问不受备案影响。代价：需在自己的设备上信任一次证书，且 Passkey 不可用（RP ID 不能是 IP）。

```bash
# 一键生成自签 CA + 服务器证书（SAN 含公网 IP 与 localhost）
sudo ./scripts/setup-https-selfsigned.sh
# 指定 IP / 证书目录 / 有效期：
# sudo PUBLIC_IP=1.2.3.4 CERT_DIR=/etc/ssl/my-blog DAYS=3650 ./scripts/setup-https-selfsigned.sh
```

Nginx 用 [`nginx-ssl-selfsigned.conf.example`](../../deploy/nginx/nginx-ssl-selfsigned.conf.example)（`server_name _;`，证书指向 `/etc/ssl/my-blog/server-fullchain.pem` 与 `server.key`），`.env` 只需：

```ini
FORCE_HTTPS=True
# Passkey 不能用 IP，无需配置 PASSKEY_*
```

访问地址为 `https://你的公网IP`。首次访问会提示证书不受信任，把脚本生成的 `/etc/ssl/my-blog/ca.crt` 下载到你自己的电脑/手机并信任后即无警告：
- **macOS**：双击导入钥匙串 → 找到 `my-blog Local CA` → 设为“始终信任”
- **iPhone**：AirDrop/邮件发送 `ca.crt` → 设置-通用-VPN与设备管理 安装 → 设置-通用-关于本机-证书信任设置 打开“完全信任”
- **Windows**：双击 `ca.crt` → 安装到“受信任的根证书颁发机构”
- **Android**：设置-安全-加密与凭据-安装证书-CA 证书

> ⚠️ **静态资源 403**：该配置让 Nginx 直发 `/static/`。若项目部署在 `/root` 下（默认 `700`），Nginx 用户无法穿越 `/root`，会全部 403。解决：`sudo chmod o+x /root`（并确保各级目录 `o+x`、文件 `o+r`），或更稳妥地把项目移到 `/opt/my-blog`、`/var/www/my-blog`。也可删掉 Nginx 的 `location /static/` 由 Flask 直接返回。
>
> 当前仓库的 Nginx 示例已启用访问日志，并在静态资源 403/404 时回退到 Flask，便于先恢复访问再排查：
> ```bash
> sudo tail -f /var/log/nginx/my-blog.access.log /var/log/nginx/my-blog.error.log /var/log/nginx/my-blog.static.access.log
> ```
> 日志里会直接看到 403 的具体 URI；`error.log` 中的 `Permission denied` 通常就是目录权限或 SELinux 上下文问题。

### 4. 启用安全选项

在服务文件中确保启用：

```ini
NoNewPrivileges=true
PrivateTmp=true
```

### 5. 定期备份

项目提供 `scripts/backup.sh`，使用 SQLite Online Backup API 生成一致性快照（WAL 模式安全），并执行 `PRAGMA integrity_check`：

```bash
./scripts/backup.sh
# 自定义目录/保留天数
BACKUP_DIR=/var/backups/my-blog RETENTION_DAYS=30 ./scripts/backup.sh
```

添加到 crontab（每天凌晨 2 点）：

```bash
crontab -e
0 2 * * * cd /var/www/my-blog && ./scripts/backup.sh >> logs/backup-cron.log 2>&1
```

---

## 💾 备份与恢复

### 手动备份

```bash
# 数据库一致性备份 + 上传文件归档（已包含完整性校验）
./scripts/backup.sh

# 单独备份配置（含密钥，注意权限）
cp .env backups/.env.$(date +%Y%m%d)
chmod 600 backups/.env.*
```

> 不要直接 `cp` 正在运行的 SQLite 数据库：WAL 模式下可能丢失已提交但尚未 checkpoint 的数据。

### 恢复数据

```bash
# 1. 停止服务
sudo systemctl stop simple-blog

# 2. 恢复数据库
cp backups/simple_blog_YYYYMMDD_HHMMSS.db db/simple_blog.db

# 3. 恢复配置（如需要）
cp backups/.env.YYYYMMDD .env

# 4. 重启服务
sudo systemctl start simple-blog
```

---

## 🔄 回滚方法

如果升级后出现问题：

### 自动回滚

```bash
# 使用回滚脚本
./scripts/rollback.sh backups/upgrade_<timestamp>
```

### 手动回滚

```bash
# 1. 停止服务
sudo systemctl stop simple-blog

# 2. 恢复数据库
cp backups/upgrade_YYYYMMDD_HHMMSS/simple_blog.db db/simple_blog.db

# 3. 回退代码
git log --oneline -10  # 查看提交历史
git reset --hard <old-commit-hash>

# 4. 恢复依赖
source .venv/bin/activate
pip install -r requirements.txt

# 5. 重启服务
sudo systemctl start simple-blog
```

---

## 📋 升级清单

升级前确认：

- [ ] 已通知用户维护时间（生产环境）
- [ ] 服务器有足够磁盘空间（至少 1GB）
- [ ] Python 3.11+ 已安装
- [ ] 已创建备份
- [ ] 知道如何回滚
- [ ] 测试环境已验证

升级后验证：

- [ ] 服务正常运行（端口 5001）
- [ ] 首页可访问
- [ ] CSS/JS 正常加载
- [ ] 知识库编辑器资源正常（`static/frontend/.vite/manifest.json` 存在）
- [ ] 迁移已全部应用（`python3 -m backend.migrations status`）
- [ ] 文章页面正常
- [ ] 登录功能正常
- [ ] 日志无错误信息

---

## 📞 获取帮助

遇到问题时：

1. **查看日志**
   ```bash
   sudo journalctl -u simple-blog -f
   tail -f logs/app.log
   tail -f logs/error.log
   ```

2. **运行验证脚本**
   ```bash
   ./scripts/verify_upgrade.sh
   ```

3. **查看相关文档**
   - [API 文档](../architecture/api-reference.md)
   - [快速启动指南](quick-upgrade.md)
   - [启动指南](startup-and-config.md)
   - [升级指南](upgrade.md)

---

## 🎉 部署完成

部署成功后，您的博客将拥有：

- ✅ **自动启动**: 系统重启后自动运行
- ✅ **崩溃恢复**: 异常退出时自动重启
- ✅ **日志管理**: 集中化的 systemd 日志与文件日志
- ✅ **安全运行**: 低权限用户和沙箱环境
- ✅ **易于升级**: 简单的 git pull 升级流程

祝您部署顺利！🚀
