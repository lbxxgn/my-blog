# 脚本与工具链索引

本索引按用途整理仓库 `scripts/` 目录下的可执行脚本（配合各目录自带的 `scripts/README.md`、`backend/README.md` 阅读）。下面列出的脚本名均与当前仓库实际文件一一对应。

> 通用原则：生产升级与备份脚本大多需要执行权限（`chmod +x scripts/*.sh`）；带数据库变更或清理逻辑的 Python/Shell 工具先看 `--help` 或 `--dry-run`，确认作用在当前 `.env` 指向的正确数据库文件上。

## 一、启动、安装与前端构建

| 脚本 | 用途与用法 |
|---|---|
| `scripts/start.sh` | 快速启动服务（检查依赖 → 应用迁移 → 提示前端构建 → 启动） |
| `scripts/build-frontend.sh` | 构建知识库 React/BlockNote 编辑器到 `static/frontend/`（依赖未变时跳过 `npm ci`，构建后校验 `.vite/manifest.json` 存在） |
| `scripts/install-service.sh` | 安装 systemd 服务单元（需 `sudo`；先跑前端构建） |

## 二、升级、回滚与校验

| 脚本 | 用途与用法 |
|---|---|
| `scripts/upgrade.sh` | 一键升级：SQLite 在线一致性备份（含 WAL 数据，备份失败立即中止）、安装依赖、构建前端、跑数据库迁移、重启与健康校验（**不执行 `git pull`**，需先手动拉取代码；端口读取 `PORT`，只清理本项目残留进程，绝不盲杀端口上的无关进程；存在 systemd 单元时统一走 `systemctl`） |
| `scripts/verify_upgrade.sh` | 升级后校验（健康检查、关键端点与迁移状态检查） |
| `scripts/rollback.sh` | 版本回滚（回退代码与恢复升级前备份） |

详细流程与注意事项见 [升级指南](../admin/upgrade.md) 和 [快速升级速查](../admin/quick-upgrade.md)。

## 三、数据库迁移与快照生成（Python）

| 命令 / 脚本 | 用途 |
|---|---|
| `.venv/bin/python -m backend.migrations` | 执行所有未应用的数据库迁移（`status` 子命令查看迁移状态） |
| `scripts/generate_schema_snapshot.py` | 在全新临时库上执行 `init_db` + 全部迁移，导出 `tests/schema_snapshot.json`（新增或修改表结构后必须运行） |
| `scripts/generate_manifest.py` | 遍历 `static/` 下的 CSS/JS 计算 MD5 前 8 位生成 `static/manifest.json`（供 `static_file()` 拼 `?v=` 版本参数；该文件 gitignore） |

## 四、智能体定时、MCP 与评测（Python）

| 脚本 | 用途与关键参数 |
|---|---|
| `scripts/agent_scheduler.py` | 外部定时器入口（cron/systemd timer 每分钟调用）。脚本内部自设 `BACKGROUND_WORKERS_DISABLED=1` 并加载 `.env`。参数：`--once`（扫一轮后退出）、`--drain`（扫后同步排空可执行队列任务）、`--interval N`（常驻模式间隔秒数，默认 60）。示例：`cd 项目目录 && .venv/bin/python scripts/agent_scheduler.py --once --drain` |
| `scripts/mcp_server.py` | MCP stdio 入口薄包装（协议与工具分发实现位于 `backend/integrations/mcp.py`，脚本路径保持不变以兼容 Claude/Cursor 配置）。参数：`--user-id N`、`--read-only` |
| `scripts/eval_companion.py` | 智能体评测 CLI：默认离线确定性基线（免费、临时库、不调 LLM）；加 `--live` 跑 30 题真实模型黄金集。参数：`--user-id`、`--limit`、`--in-place`（默认快照副本隔离）、`--output 文件.json`、`--fail-under 0.8`。详见 [评测手册](evaluation.md) |

## 五、备份与运维 Shell / Python

| 脚本 | 用途 |
|---|---|
| `scripts/backup.sh` | 命令行手动执行全量备份（配合后台「自动备份」机制，产物默认在 `backups/`） |
| `scripts/deploy_image_optimization.sh` | 部署图片优化相关变更（服务与依赖检查） |
| `scripts/regenerate_optimized_images.py` | 按当前按宽分档规则（thumbnail/medium/large/feed）重生成历史图片的多尺寸 WebP 优化版本，默认只更新尺寸不符的记录；支持 `--dry-run` / `--limit N` / `--all` |
| `scripts/cleanup_image_residue.py` | 清理图片优化体系历史残留：旧单文件产物（`*_optimized.webp` / `*_thumb.webp`）、`optimized/` 孤儿与中断 `.tmp` 文件；`--prune-dangling-records` 清理原图丢失的失效记录（删前自动备份数据库）、`--check-stale` 检测旧版过窄优化图并提示重生成。默认试运行，加 `--apply` 实际删除，支持 `--json` |
| `python -m backend.services.media_cleanup`（兼容入口 `backend/image_cleanup_tool.py`） | 检查/清理失效或无引用图片记录；强烈建议先 `--dry-run` 预览（内置数据库备份），逻辑位于 `backend/services/media_cleanup.py`，见 [backend/README.md](../../backend/README.md) |

## 六、HTTPS 与证书运维

| 脚本 | 用途与场景 |
|---|---|
| `scripts/setup-https-selfsigned.sh` | IP 直连访问的自签 CA 与 HTTPS 证书生成/配置（适合无备案域名的云服务器；**IP 不能做 Passkey RP ID**） |
| `scripts/setup-https-sslip.sh` | 用公网 IP 生成 `x-x-x-x.sslip.io` 主机名并申请 Let's Encrypt 证书（适合海外可直接用 sslip.io 访问的服务器；Passkey 可用域名） |
| `scripts/cleanup-https-sslip.sh` | 清理 sslip.io 方案的定时续期与 Let's Encrypt 配置残留 |
| `scripts/make-apple-cert-profile.sh` | 生成 Apple 设备描述文件（iOS/macOS 安装自签 CA 证书用） |

详细使用步骤与客户端安装说明见 [自签 HTTPS（IP 访问）运维手册](../admin/https-self-signed.md)。

## 七、代码质量、无障碍与扩展同步

| 命令 / 脚本 | 用途 |
|---|---|
| `make lint` | `compileall -q backend tests scripts extensions` + `ruff check backend tests scripts extensions` + 全部 `.sh` 的 `bash -n` |
| `make css-check` / `scripts/css_clean.py` | 检查 CSS 重复选择器；不带 `--check` 运行可用于格式化与合并重复规则（`--dry-run` 预览） |
| `make js-check` | 对 `static/js/`（不含 vendor）、扩展 JS 与 `static/sw.js` 执行 `node --check`（已纳入 `make check`） |
| `make extension-check` | 执行 `scripts/sync-extensions.sh --check`（只读比对）并校验扩展/PWA manifest JSON（已纳入 `make check`） |
| `scripts/a11y_check.py` | 无障碍巡检脚本（自动读 `.env` 管理员账号登录巡检页面；退出码恒为 0 供人工看报告，不是 CI 阻断卡口）。用法：`python scripts/a11y_check.py [base_url]` |
| `scripts/sync-extensions.sh` | 把浏览器扩展权威源码（`extensions/browser/` 的 `popup/`、`content/`、`background/`）同步到 Safari 扩展目录；`--check` 只检查不写文件 |
| `scripts/diagnostics/api_perf_check.py` | API 性能诊断检查（详见 `scripts/diagnostics/README.md`） |

## 八、扩展目录自带的辅助脚本

- `extensions/browser/generate-api-key.py`：为指定用户生成新的扩展 API Key（写入 `api_keys` 哈希）。支持 `--username <名>`、位置参数或省略参数交互输入；可从任意目录运行，数据库遵循 `.env` / `DATABASE_URL`。推荐直接使用 Flask CLI `generate-api-key`（见下节）。
- `extensions/browser/setup-test.sh` 与 `TESTING.md`：浏览器扩展本地加载与功能测试辅助（详见 `extensions/browser/README.md`）。

## 九、Flask CLI 命令（不是脚本文件，但常配 cron 使用）

通过 `.venv/bin/flask --app backend.app <command>` 调用（注册在 `backend/bootstrap/cli.py`）：

- `flask --app backend.app init`：初始化数据库并创建初始管理员；
- `flask --app backend.app generate-api-key --username <用户名>`：为活跃用户生成 API Key（明文仅输出一次，数据库仅存哈希）；
- `flask --app backend.app weekly-review`：生成每周回顾（供 cron 定期执行，如每周一）；
- `flask --app backend.app companion-proactive`：触发一次伴侣低频主动回看检查（在外部调度器尚未覆盖或单独验证时使用）；
- `flask --app backend.app prune-logs [--dry-run]`：按保留策略清理过期日志。

## 十、迁移、旧清理脚本注意事项

- `backend/migrations/` 目录下还有个别历史回滚脚本（如 `rollback_drafts.py`、`rollback_image_optimization.py`），它们对应特定历史迁移的回滚场景，**不要随意对当前库执行**；正常升级回滚优先走 `scripts/rollback.sh` + 数据库备份恢复。
