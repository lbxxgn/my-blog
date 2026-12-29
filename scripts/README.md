# 项目脚本

此目录包含项目维护和部署相关的脚本。

## 📋 脚本说明

### 🚀 启动和安装

#### start.sh
快速启动开发服务器（检查依赖 → 应用迁移 → 提示缺失的前端构建）
```bash
./scripts/start.sh
```

#### build-frontend.sh
构建知识库编辑器前端（`static/frontend/` 不入库；依赖变化时才执行 `npm ci`，并校验 manifest 是否生成）
```bash
./scripts/build-frontend.sh
```

#### install-service.sh
安装 systemd 服务（需要 sudo 权限；需要先构建前端，否则会提示构建命令）
```bash
sudo ./scripts/install-service.sh
```

### 🔄 升级和维护

#### upgrade.sh
系统升级脚本，自动执行：
- 数据库备份
- 依赖安装
- 数据库迁移
- 前端构建（`scripts/build-frontend.sh`）
- 服务重启

注意：脚本**不执行 `git pull`**，需先手动拉取代码。
```bash
git pull origin main
./scripts/upgrade.sh
```

#### backup.sh
SQLite 一致性备份（Online Backup + 完整性校验），避免直接 `cp` 在 WAL 模式下拿到不一致快照
```bash
./scripts/backup.sh
```

#### rollback.sh
回滚到上一版本（紧急情况使用）
```bash
./scripts/rollback.sh backups/timestamp
```

#### verify_upgrade.sh
验证升级是否成功（含迁移、后台任务表、`static/frontend/.vite/manifest.json` 等检查）
```bash
./scripts/verify_upgrade.sh
```

### 🔧 工具脚本

#### regenerate_optimized_images.py
按「按宽度分档」的新规则重新生成已有图片的优化版本（旧规则把竖图压到很窄，高分屏会发虚）。
默认只处理尺寸不达标的记录，可重复执行；`--dry-run` 只统计，`--limit N` 分批处理。
```bash
.venv/bin/python scripts/regenerate_optimized_images.py --dry-run
.venv/bin/python scripts/regenerate_optimized_images.py --limit 200
```
执行后需要重启服务，让图片尺寸缓存失效。

#### deploy_image_optimization.sh
图片分档上线的完整流程：预检 → 备份数据库 → 扫描 → 分批重生成 → 重启服务 → 校验
（服务名默认 `simple-blog`，可用 `SERVICE_NAME=` 覆盖）。
```bash
./scripts/deploy_image_optimization.sh --dry-run   # 只看有多少条待处理
./scripts/deploy_image_optimization.sh             # 正式执行
./scripts/deploy_image_optimization.sh --pull      # 先 git pull --ff-only 再执行
```

#### generate_manifest.py
生成传统静态资源版本 manifest
```bash
python3 scripts/generate_manifest.py
```

#### generate_schema_snapshot.py
重新生成 `tests/schema_snapshot.json`（新增/修改迁移后必须执行，否则 CI 失败）
```bash
.venv/bin/python scripts/generate_schema_snapshot.py
```

#### css_clean.py
统一页面级 CSS 格式并检查重复选择器（`make css-check` / `make check` 会调用）
```bash
python3 scripts/css_clean.py --check static/css/*.css
```

#### a11y_check.py
用 axe-core 对本地站点做 WCAG 2A/2AA 无障碍巡检（需先启动本地服务、安装 Playwright 与前端依赖，详见脚本头部说明）
```bash
python3 scripts/a11y_check.py [base_url]
```

#### setup-https-sslip.sh
无域名 HTTPS：用 `你的IP.sslip.io` 申请 Let's Encrypt 免费证书（免域名、免备案）
```bash
sudo ./scripts/setup-https-sslip.sh
# 可选：PUBLIC_IP=1.2.3.4 EMAIL=me@example.com STAGING=1
```

#### setup-https-selfsigned.sh
IP + 自签证书 HTTPS（大陆云服务器用域名会被 ICP 备案拦截时使用）
```bash
sudo ./scripts/setup-https-selfsigned.sh
# 可选：PUBLIC_IP=1.2.3.4 CERT_DIR=/etc/ssl/my-blog DAYS=3650
```

#### make-apple-cert-profile.sh
由自签 CA 生成 iPhone 用的 `.mobileconfig` 配置描述文件（Safari 点开即安装）
```bash
sudo ./scripts/make-apple-cert-profile.sh
# 可选：CERT_DIR=/etc/ssl/my-blog OUT=/tmp/my-blog-ca.mobileconfig
```

#### cleanup-https-sslip.sh
清理 sslip.io + Let's Encrypt 方案残留（webroot / certbot 数据 / 定时器）
```bash
sudo ./scripts/cleanup-https-sslip.sh
# 可选：REMOVE_CERTBOT=1 卸载 certbot；REMOVE_EPEL=1 移除 EPEL 源；DRY_RUN=1 仅预览
```

### 🧪 诊断脚本

诊断和性能分析脚本统一放在 `scripts/diagnostics/`：

- `api_perf_check.py` - 后端接口性能检查

### 🔗 其它

- `sync-extensions.sh` - 同步浏览器扩展 / Safari 扩展的共享代码；加 `--check` 时只校验一致性、不修改工作区（已纳入 `make check` 的 `extension-check`）

### ✅ 无打包源码与扩展门禁

- `make js-check`：对 `static/js/`（不含 `vendor`）、扩展目录 JS 与 `static/sw.js` 执行 `node --check`。
- `make extension-check`：校验 Chrome/Safari 共享文件未漂移，并解析扩展与 PWA manifest JSON。
- `make lint`：除 `compileall` 与 `ruff`（覆盖 `backend tests scripts extensions`）外，还对所有 `.sh` 执行 `bash -n`。
- `generate_manifest.py` - 生成静态资源版本 manifest

## 📚 使用文档

详细使用方法请参考：
- [脚本与工具链索引](../docs/development/scripts-guide.md)（含新增的 `agent_scheduler.py`、`mcp_server.py`、`eval_companion.py` 等）
- [部署指南](../docs/admin/deployment.md)
- [启动与配置指南](../docs/admin/startup-and-config.md)
- [升级指南](../docs/admin/upgrade.md)
- [个人智能体运维手册](../docs/admin/personal-agent-ops.md)（外部定时器 cron 配置）

## ⚠️ 注意事项

1. **权限**: 大部分脚本需要执行权限（`chmod +x`）
2. **备份**: 升级脚本会自动备份，但建议手动备份重要数据
3. **测试**: 建议先在测试环境验证升级脚本
4. **日志**: 升级过程会输出详细日志，请检查是否有错误

## 🔍 故障排查

如果脚本执行失败：
1. 检查文件权限：`ls -l scripts/`
2. 查看错误日志：`tail -f logs/app.log`
3. 手动测试：直接运行脚本中的命令
