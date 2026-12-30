# 全系统功能清单（Feature Catalog）

> **适用版本**：2026-12（含个人智能体平台、统一日常随记、自主任务调度、多模态看图与统一编辑器副驾驶）
> 本文是系统最完整的功能地图：按模块列出功能、入口地址、使用端与前置条件。路径均为站内相对路径（如 `/agent`）。

**图例**
- 🔧 = 需要先完成配置（AI Key / Embedding / 推送渠道 / HTTPS 域名等，见文末「配置前置汇总」）
- ⭐ = 容易被忽略、但很值得用起来的功能
- 「端」中：🌐 全端（PC + 手机浏览器自适应）｜📱 手机场景优先设计，PC 同样可用

---

## 一、日常随记与统一笔记（随手记）

统一「+」弹窗与 `/agent` 时间线面向所有登录作者。随记底层统一存进 `posts` 笔记体系（`type='note'`，`post_type='blog'`），不再与旧日记表割裂；旧 `journal_entries` 记录合并展示在时间线上。

| 功能 | 入口 | 端 / 前置 | 说明 |
|---|---|---|---|
| 统一速记弹窗 ⭐ | 全站底部「+」/「📝 随手记」 | 🌐 登录即可 | 默认「🔒 私密」，一键「🔒 记下（私密）」免确认、留在当前页；公开模式有二次确认防误发 |
| 可见范围记忆 | 速记弹窗 | 🌐 | 记住上次选择的可见范围（`localStorage`），默认仍私密 |
| 日常随记时间线 | `/agent`「随记时间线」 | 🌐 | 按本地日期浏览合并后的随记与旧记录，补心情、标签、修改内容（`PATCH /api/agent/journal/<id>`） |
| 语音转文字填入（不落库） | 「+」弹窗 🎙️ 按钮 | 📱🔧 需 HTTPS 麦克风权限 + ASR 模型 | `/api/agent/transcribe` 只转文字进输入框预览，临时音频即删，确认后再保存 |
| 语音上传保留原音（API） | `POST /api/agent/voice` | 登录或 API Key + ASR | 写私密随记并保留音频文件，通过 `/api/agent/note-audio/<id>` 限本人回听 |
| 自然语言补记日期与心情 | 对伴侣说「记一下我昨天…」 | 🌐🔧 AI + 伴侣开启 | 工具 `create_journal` 写私密随记，支持 `entry_date`、`mood`、`kind`、`tags` |
| 笔记转正式文章 | 后台文章管理 | 🖥️/🌐 | 把轻量笔记升级为正式对外文章 |

---

## 二、个人伴侣（陪伴对话、自我理解）

入口：首页侧栏小窗 `/`、文章详情内嵌「和这条聊聊」、全屏空间 `/companion`、伴侣高级设置 `/admin/companion`。前置：启用 AI 对话模型并在 `/admin/companion` 开启伴侣。

| 功能 | 入口 / 方式 | 前置 | 说明 |
|---|---|---|---|
| 多话题对话管理 ⭐ | `/companion` 顶部话题下拉栏 | 🌐 | 新建、切换、重命名、归档自由话题；各话题历史隔离；首句自动起标题 |
| 5 种交流方式 | 输入框旁下拉框 | 🌐 | 随便聊聊 / 先理解我不急着建议 / 帮我理清 / 给我一个不同角度 / 陪我理解决策；当句明确指令优先 |
| 围绕单条记录聊 | `/companion?post_id=<id>` 或详情页内嵌 | 🌐 | 当前记录全文进上下文，专属私密会话与历史连续 |
| 「不带过去印象看一次」（盲评双视角） ⭐ | 输入框旁按钮 | 🌐 | 仅下一次生效：独立盲评只看当前处境与权限内原文，与「熟悉你的视角」并排对照并给出分歧卡 |
| 真实多轮 + 流式输出 | `/companion` 对话 | 🌐 | 历史以真实 user/assistant 角色传入（保护缓存与语境），SSE 逐字流式输出，断流回退普通 POST |
| 工具执行实时状态与轨迹 ⭐ | 自动出现 | 🌐 | 调工具时状态栏显示友好进度（`status`/`tool_step` SSE），回复下方可展开「本次查找与处理过程」，持久化在 `meta.tool_trace` |
| 气泡内操作卡片 | 自动出现 | 🌐 | 目标提案「确认启用/忽略」、提醒「取消提醒」、草稿链接、发布「确认发布」、随记/文档链接 |
| 长期 Agentic 记忆工具 | 对话中自然语言 | 🌐 | 模型自主 `recall_memory` / `save_memory` / `update_memory` / `forget_memory`，词法+向量混合召回 |
| 显式记住 / 忘掉 | 直接说「记住…」「忘掉…」 | 🌐 | 不走多轮模型决策即时落库；忘掉带**墓碑防复活**与不再主动提及名单 |
| 时序替代与 Dreaming 大整理 | 自动后台 + 手动触发 | 🌐 | 冲突事实以新替旧但保留 `superseded` 历史；Dreaming 合并整理带整批快照，后台可一键回滚审计日志 |
| ACE 条件风格经验计数 | 后台自动归因 | 🌐 | 注入本轮的 `style_ids` 按用户反馈记 `helpful` / `harmful` 计数，超阈值自动降权 |
| 点赞 / 点踩 / 重写分离 ⭐ | 回复下方反馈条 | 🌐 | 👍 存语感示例；👎 **零模型秒回不改原文** + 原因 chips（太套路/事实不对/太长了/语气不对）；只有点「重写这条」才重写并提炼风格经验 |
| 纠正与相处规则 | 「这句理解偏了」 | 🌐 | 写入用户断言与「AI 误读笔记」；可勾选同时作为以后生效的相处规则 |
| 用户断言 / 假设反馈 / 长期问题 | `/admin/companion` 与画像页签 | 🌐 | 正式断言优先；假设分支持/反例/独特结果证据；最多 3 个长期问题可约定续聊日期 |
| 完整自我画像（人读小册子） | `/companion`「自我画像」或后台 | 🌐🔧 | 综合资料卡、记忆、断言与选择历史写成给你读的文章，不直接塞回模型当标签背，保留 20 个版本 |
| 伴侣人设、思考档位与专用模型 | `/agent` 对话与人设 或 `/admin/companion` | 🌐 | 自定义 `persona_prompt`、`chat_thinking_level`（闲聊默认关思考、决策开 low）、`chat_model` 专用对话模型、`preferred_name`、`about_user` |
| 阅读范围与排除来源 | `/admin/companion`「阅读范围」 | 🌐 | 私密 `include_private`、未发布 `include_unpublished` 独立开关；分类/标签排除；单篇「不用于长期理解」 |
| 低频主动接话 | 后台自动（定时器 + 页面预检） | 🌐 | 到期回看/新证据改变理解/约定续聊/直接冲突四类；3 天间隔、14 天话题冷却、22:00–08:00 安静、刚聊不打扰；气泡「少提这个」反馈 |
| 理解深度回填与历史取消 | `/admin/companion`「高级维护」 | 🌐🔧 | 30/90/180/365 天或全量分批复位游标回填，可中途取消；月度回顾生成 |
| 月度理解与回顾 | `/api/companion/reviews/<period>` | 🌐 | 按月汇总理解变化，后台可查看与生成 |

---

## 三、个人智能体：工具、自动化与执行审计

入口：`/agent`（顶部导航「日常速记」）+ `/companion` 对话 + REST API `/api/agent/*`。

| 功能 | 入口 / 工具 | 说明 |
|---|---|---|
| 跨空间统一检索 `search_records` | 对话自动调用 / API | FTS5（trigram 优先，缺则自动降级 unicode61）+ 中文 bigram LIKE + 向量 RRF；覆盖博客/随记/知识库/日记/卡片/**网页批注**，支持日期范围与 `tag` 过滤 |
| 时间线与全文 `get_timeline` / `get_full_document` | 对话自动调用 | 精确按日期拉时间线；按 `source_type`+`id` 读全文（翻页 `offset`），附带标签与**双向链接笔记 `linked_notes`** |
| 确定性预检索 ⭐ | 代码层自动注入 | 相对日期（昨天/前天/上周/某月某日等）自动拉 `<timeline_context>`；个人/知识库问题自动预查 `<auto_retrieved_sources>`；**严格经过伴侣私密/草稿开关与排除项过滤** |
| 修复短问误判闲聊 | 内置逻辑 | ≤22 字含个人/时间/查找线索的问题（如“我昨天记了什么？”）不再被当成闲聊跳过检索 |
| 动态工具子集 | 每轮自动选择 | 核心工具常驻（记忆 4 个 + 检索/时间线/全文/速记/草稿/网页），按关键词与模式挂载提醒/目标/改稿整理/发布工具，减少 token 与误选 |
| 网页正文抓取 `fetch_url` | 对话发链接 | 抓 HTML 去导航/脚本正文（`<webpage_text>` 隔离不可信文本），最多 3 跳重定向逐跳 SSRF 校验、超时 12s、大小 2MB 上限、缓存 5 分钟翻页 |
| 改文档 `update_document` | 对话要求改稿 | 仅限本人私密随记或未发布草稿，覆盖前写 `post_revisions` 快照；已发布正式文章拒绝覆盖 |
| 整理文档 `organize_document` | 对话要求归类 | 设置标签（最多 8 个）或调整分类（校验分类存在） |
| 创建未发布草稿 `create_draft` | 对话要求写成文章 | 写私密未发布博客或知识库草稿，给编辑链接 |
| 安全发布确认（令牌二次确认） ⭐ | `prepare_publish` + 气泡「确认发布」 | 模型只生成 30 分钟一次性令牌（表 `agent_confirmations`），本人登录点按钮调 `/api/agent/confirmations/<token>/execute` 原子消费后才公开发布；他人/过期/重复使用均拒绝 |
| 自定义周期任务 `agent_scheduled_tasks` | `/agent`「智能体设置」周期任务卡 / API | 自然语言指令按每天或每周指定星期定点执行，跑有界工具循环（只开放读与安全写，禁直接改稿/发布），结果写对话 + 可选推送，支持「无新内容静默 `__SILENT__`」、立即运行预览、启停、删除 |
| 周期重复提醒 | 对话或 API | `repeat_type`（`none/daily/weekly`）与 `repeat_weekdays`，派发后自动推进下次触发时间（过期首次自动顺延下一期），`last_sent_at` 记录 |
| 定时简报与周审计 | `/agent`「智能体设置」/ `/review` | 早间简报、晚间轻复盘、周日 20:00 周成长审计（写知识库 + 对话 + 推送）；支持手动立即运行 |
| 目标管理 | `/agent`「目标与提醒」/ 对话 | `active`/`proposed`/`paused`/`done`/`dropped` 状态机，提案需确认，进展带备注与数值增减 |
| 模型三档分层 | `/agent`「模型分层」/ `agent/models.py` | `fast_model`（抽取/反思/快模型）、`chat_model`（日常对话）、`reason_model`（深复盘/周审计），未填回退默认对话模型 |
| 手机推送渠道 | `/agent`「智能体设置」 | Server酱（SendKey 或 URL）、Telegram Bot（Token + chat_id）、自定义 Webhook；一键测试推送与失败原因提示 |
| 运行审计 `agent_runs` | `/agent`「运行审计」/ `GET /api/agent/runs` | 记录 `chat`、`scheduled_task`、`briefing_*`、`editor_copilot` 的 usage、延迟、工具调用与状态；近 7 天成本/Token 汇总 |
| MCP 外部工具服务 | `scripts/mcp_server.py` | 通过 stdio JSON-RPC 把同一套工具暴露给 Claude Desktop 等外部客户端，支持 `--user-id` 与 `--read-only` |

---

## 四、视觉多模态（看图能力）🔧

前置：对话模型支持多模态且看图开关未关闭。开关位置：`/agent` →「智能体设置」→「对话与人设」→「图片识别 / 看图能力」。

| 功能 | 入口 / 机制 | 说明 |
|---|---|---|
| 模型能力自动识别 | `vision.model_supports_vision` | 识别 Qwen-VL、GPT-4o/4.1/5、Claude 3+/4、Gemini 1.5/2/3、GLM-4V/4.5V、InternVL、LLaVA、豆包 Vision、DeepSeek-VL 等，排除嵌入/语音/纯文本模型 |
| `vision_enabled` 三档设置 | `auto` / `on` / `off` | `auto` 按模型名识别；`on` 强制开启（适合自定义模型别名）；`off` 彻底不发图片 |
| 聊天发图上传与预览 | `/companion` 与详情页伴侣框「🖼️ 发图」 | `POST /api/companion/upload-image`（≤15MB、40MP 像素上限、PIL 验证、去 EXIF 转 JPEG 存 `uploads/companion/<uid>/`）；输入框上方缩略图预览可删 |
| 用户气泡图片展示 | 消息 `meta.images` | 历史消息持久化展示缩略图，点击新标签打开原图 |
| 自动附图到对话 | 当前记录带图或命中视觉线索 | 本地图由服务端 Pillow 缩放至最长边 1280 转 JPEG base64 data URL（私有图也能送达云端模型）；外链图传 URL |
| 模型主动看图工具 `look_at_images` | 对话与副驾驶工具 | 对话里按 `source_type`+`id` 读记录图片；副驾驶额外支持 `source_type="draft"` 看**当前未保存草稿里的图片**；图片以 user 多模态消息注入工具轮次之间 |
| 图片安全与降级 | 自动机制 | 图片内容声明为不可信资料（不执行其中文字指令）；关图时明确告知模型“看不到，别编造”；接口拒绝图片格式时自动剥离图片降级纯文本重试 |

---

## 五、编辑器 AI 副驾驶（统一 Agent）

入口：博客编辑器 `/admin/new`、`/admin/edit/<id>` 底部「AI 整理 / 写作助手」面板；知识库编辑器 `/knowledge/doc/<id>/edit` 右侧栏「AI」面板。后端统一接口 `POST /api/agent/copilot`。

| 功能 | 博客 Quill 侧栏 | 知识库 AiPanel（React/BlockNote） |
|---|---|---|
| 统一工具循环与素材能力 | 查记忆、混合搜旧文/知识库/卡片/批注、读全文、标签分类、网页、看草稿图片 | 完全相同 |
| 自由对话副驾驶框 ⭐ | 顶部对话框，Ctrl/⌘+Enter 发送，显示回复 + 执行轨迹 + 提案预览卡（带「撤销这次修改」按钮） | 对话列表显示回复与步骤摘要，支持多轮上下文 `history` |
| 选区感知改稿 | 捕获 `quill.getSelection(false)` 选中文字，优先 `replace_selection` 精准替换 | 获取 BlockNote 选中块，用 `editor.replaceBlocks` 替换 |
| 提案式安全改稿 | `propose_draft_edit`（HTML 经 `bleach` 白名单清洗）→ 插入光标处/替换选中/追加末尾/插入开头/替换全文 + 一键撤销 | `propose_draft_edit`（Markdown）→ 光标块后/末尾/替换选中块/替换全文，原生块操作可 Ctrl/⌘+Z 撤销 |
| 整理建议卡 | 手动「整理内容」走副驾驶产出建议；保留逐项「应用」与「应用全部建议」 | 「整理标题/摘要/标签」产出建议卡，「应用建议」一次写入标题/标签/分类 |
| 快捷预设按钮 | 整理、标题、标签、摘要、续写、重组全文、相关文章 7 个手动按钮全部走 `/api/agent/copilot` | 整理、摘要、续写、润色选中段/全文、找我的相关旧素材按钮全部走同一接口 |
| 自动预填成本控制 | 打字停顿约 1.4 秒的 `auto` 预填保留轻量接口，不触发多工具循环 | 仅手动触发，不自动跑模型 |
| 副驾驶运行审计 | 写 `agent_runs`（`run_type='editor_copilot'`）+ `ai_tag_history` | 同左 |

---

## 六、博客创作与内容管理

| 功能 | 入口 | 说明 |
|---|---|---|
| Quill 博客编辑器 | `/admin/new`、`/admin/edit/<id>` | 富文本 HTML / Markdown / 源码三模式，表格、代码块、粘贴保留格式 |
| 笔记转文章 / 知识沉淀 | 后台管理 / 文章页「沉淀到知识库」 | 笔记升级为正式文章；文章转知识库文档（`/post/<id>/precipitate`），知识库文档也可转博客（`/knowledge/doc/<id>/to-blog`） |
| 草稿自动保存与冲突检测 | 编辑器自动 / `/api/drafts` | 本地 + 服务端草稿同步、多设备冲突提示与恢复选择 |
| 历史修订版本 | `/admin/revisions/<post_id>`（编辑器「历史版本」入口） | 每次保存前自动快照（保留 100 版），可查看与恢复 |
| 定时发布 | 编辑页发布时间设置 | 未来时间（`publish_at`）由后台任务自动发布 |
| 软删除与回收站 | `/admin/trash` | 删除进回收站，可恢复或彻底清除 |
| 批量管理 | `/admin/` | 批量改分类、删除、发布/下线、加标签、改访问级别 |
| 访问控制四档 | 编辑页 / 速记弹窗 | 公开 `public`、登录可见 `login`、密码保护 `password`（密码哈希）、私密 `private` |
| 分类 / 标签 / 归档 / 作者页 | `/admin/categories`、`/admin/tags`、`/archive`、`/category/<id>`、`/tag/<id>`、`/author/<id>` | 博客标签页只聚合博客文章标签；知识库分类独立树（`space='knowledge'`） |
| 文章评论 | 文章详情页底部 + `/admin/comments` | 评论开关、后台审核管理 |
| 导入 / 导出 | `/admin/import`、`/admin/export` | JSON / Markdown 批量导入；Markdown / JSON 打包 ZIP 导出 |
| RSS / 分享 | 模板与分享按钮 | 文章分享（系统分享面板、微博/微信二维码 `/api/share/qrcode`） |
| 发布防重 | 自动机制 | 60 秒内相同标题+正文自动去重防连点重复入库 |

---

## 七、知识库与扩展采集

| 功能 | 入口 | 说明 |
|---|---|---|
| 知识库独立空间 | `/knowledge`（重定向/首页树） | 目录树多级分类、拖拽排序、新建/重命名/删除目录 |
| BlockNote 块编辑器 | `/knowledge/doc/new`、`/knowledge/doc/<id>/edit` | React 19 + BlockNote 编辑器，右侧 AI / 元信息 / 相关 / 目录四面板 |
| 自动保存与并发冲突保护 | `/knowledge/doc/<id>/autosave` | 未提交修改自动暂存与恢复提示；正式保存带版本 CAS 冲突保护 |
| 文档浏览与搜索 | `/knowledge/documents`、`/knowledge/search`、`/knowledge/category/<id>` | 全部文档列表、目录聚合与关键词检索 |
| 扩展采集入知识库 | API `/knowledge_base/api/plugin/*` 与顶层 `/api/plugin/*` | 浏览器扩展划词采集直接写入知识库默认目录「资料卡片（外部收藏素材）」，同 URL 自动合并追加、标签入标签体系、原文链接独立保存；旧卡片与网页批注表已移除 |
| 历史页面兼容跳转 | `/knowledge_base/incubator`、`/knowledge_base/timeline`、`/knowledge_base/quick-note` | 前两个重定向到 `/knowledge`，`quick-note` GET 跳 `/agent`、POST 兼容建私密随记 |

---

## 八、搜索、命令面板与回顾

| 功能 | 入口 | 前置 / 说明 |
|---|---|---|
| 博客混合搜索 | `/search` | 默认关键词模式已接入统一混合检索（FTS + bigram LIKE + 向量 RRF），不再纯 LIKE；匿名只搜公开博客、密码文章摘要隐藏 |
| 统一搜索 API / 命令面板数据 | `GET /api/search/all` | 跨已发布博客与个人知识库文档混合检索返回 |
| 语义搜索 | `/search?source=semantic` 🔧 | 向量相似度排序 + 相似度徽标，需 Embedding 配置 |
| Cmd / Ctrl + K 命令面板 ⭐ | 全站快捷键 `Ctrl/⌘+K` | 跨库搜索 + 新建文章/写文档/去回顾/切主题等快捷动作 |
| 编辑器写作时相关提示 | 博客编辑器「相关」面板 🔧 | 正文 >200 字停顿 2 秒自动推荐相关内容（`/api/related`） |
| 回顾页热力图 | `/review` | 近一年写作热力、总量/活跃天数/连续天数统计 |
| 那年今日 | `/review` 与首页侧栏 | 历年同月同日内容自动回顾 |
| 成长周审计与往期周回顾 | `/review` 主卡片与折叠区 | 新成长审计主入口（存知识库）+ 旧版每周回顾接口 `/api/review/weekly`（及 `flask weekly-review` CLI）保留 |
| 公开全文检索模型函数 | 模型 `search_posts` | 模型层保留 `search_posts`（供历史调用方与 API），搜索页与统一搜索网关用新混合网关 |

---

## 九、媒体、主题、PWA 与移动端体验

| 功能 | 说明 |
|---|---|
| 图片上传与多尺寸优化 | 支持 HEIC/HEIF、AVIF；自动压缩转 WebP，生成 `thumbnail/medium/large/feed` 多档尺寸与 `srcset`/`sizes` |
| HDR 全景图支持 | 带 gain map 的 HEIC/AVIF 另存 `-hdr` 母版供高动态范围屏幕展示；宽幅全景图支持系统全景查看 |
| 图片灯箱与代码复制 | 文章图片点击灯箱放大浏览，代码块一键复制 |
| 图片清理 CLI | `python backend/image_cleanup_tool.py`（先 `--dry-run` 预览，支持自动备份后清理） |
| 自定义站点图标 | `/admin/site` 上传站点图标，可拖动正方形选框裁剪 favicon / iOS 图标 / PWA 图标 |
| 伴侣显示名称 | `/admin/site` 设置（默认「伴侣」，≤24 字），全站对话角色名同步显示 |
| 暗色模式与阅读体验 | 深浅色切换、响应式排版、阅读进度条、懒加载、滚动动画 |
| 移动端底部导航与下拉刷新 | 首页 / 发现 /「+」速记 / 文章 / 我的；下拉刷新、无限滚动、移动端居中/底部速记弹窗 |
| PWA 与离线兜底 | `manifest.json` 与 `sw.js`（需 HTTPS）：可添加到主屏幕、离线兜底页与已访问页面离线重开 |
| 分享集成 | 系统分享面板（iOS AirDrop/微信等）+ 二维码接口 `/api/share/qrcode` |

---

## 十、多用户、认证与安全

| 功能 | 入口 / 说明 |
|---|---|
| 三档角色 | `admin`（全部管理权限）、`editor`（编辑权限）、`author`（作者，管理自己文章与私密内容） |
| 用户管理 | `/admin/users`（admin 专属）增删用户、改角色与状态；停用用户不可登录 |
| 修改密码与 Passkey 设备 | `/change-password`：改密、给当前设备登记 Passkey、查看与删除已绑定设备 |
| Passkey 免密登录 🔧 | `/login` 点「使用 Face ID / Touch ID 登录」（需 HTTPS + 域名 RP ID，不能裸 IP；相关环境变量 `PASSKEY_RP_ID` / `PASSKEY_ALLOWED_ORIGINS` / `PASSKEY_RP_NAME`） |
| 受信任设备记住登录 | `REMEMBER_DEVICE_DAYS`（默认 90 天） |
| API Key 认证 | 供浏览器扩展与部分开放 API 调用（`api_key_required`）；生成脚本 `extensions/browser/generate-api-key.py` |
| 基础安全防线 | Flask-WTF CSRF、Flask-Limiter 速率限制、CSP 安全响应头、HttpOnly/SameSite Cookie、`FORCE_HTTPS` Secure Cookie、`TRUST_PROXY_HEADERS` 真实 IP、bleach 正文 XSS 白名单、参数化 SQL |

---

## 十一、采集、集成与开放能力

| 功能 | 位置 | 说明 |
|---|---|---|
| Chrome / Edge 扩展（MV3） | `extensions/browser/` | 一键采集网页（默认存「转载」分类文章，可加标签/笔记）、保存网页高亮与批注；`README.md` 含安装说明 |
| Safari 扩展 | `extensions/safari/` | 共享代码由 `./scripts/sync-extensions.sh` 从 `extensions/browser/` 同步，请勿直接改 Safari 侧共享文件 |
| 插件开放 API | `/knowledge_base/api/plugin/submit`、`validate`、`sync-annotations` 等 | 供扩展通过 API Key 校验身份、提交采集与同步批注 |
| MCP 工具服务 | `python scripts/mcp_server.py --user-id <uid> [--read-only]` | stdio MCP 协议（initialize / tools/list / tools/call）暴露同一套工具给桌面 AI 客户端；`--read-only` 只开放读与 `recall_memory` |
| 智能体数据 REST API | `/api/agent/*`、`/api/companion/*` | 支持浏览器会话或 API Key（部分端点 `@api_key_required`），详见 [API 参考](../architecture/api-reference.md) |
| 外部定时调度与 CLI | `scripts/agent_scheduler.py`、`flask companion-proactive`、`flask weekly-review` | 支持不用 Web 内嵌线程，改由 cron / systemd timer 外部调度 |

---

## 十二、后台管理与运维部署

| 功能 | 入口 / 命令 | 说明 |
|---|---|---|
| 后台仪表盘与全站管理 | `/admin/` | 文章、分类、标签、评论、用户、站点设置 |
| 站点信息与图标 | `/admin/site` | 站点名称/副标题/作者、图标裁剪、伴侣显示名称 |
| 全量 ZIP 备份与恢复 | `/admin/backup` | 打包数据库与上传文件（含大小上限校验），定时自动备份（默认每 7 天保留最近 5 份，可用环境变量调），恢复后可配置自动重启 |
| AI 供应商与模型目录 | `/admin/ai/configure`（AI 设置）、`/admin/ai/catalog`（目录管理） | 内置阿里百炼（11 个模型目录）与 DeepSeek；支持新增自定义 OpenAI 兼容供应商与模型、保存多份密钥随时切换当前模型 |
| Embedding 配置与索引重建 | `/admin/ai/configure` Embedding 区块 | 测试连接、重建向量索引 |
| AI 使用历史 | `/admin/ai/history` | 查看各次调用动作、模型、Token 用量与成本 |
| 版本化数据库迁移 | `python -m backend.migrations` / `status` | `schema_migrations` 表跟踪版本（当前至 `039_agent_vision_copilot`）；非 DEBUG 默认 `AUTO_MIGRATE=True` 启动自动应用；全部迁移幂等 |
| 后台任务队列 | 自动运行（`background_tasks`） | 优先级 `priority`、部分唯一索引 `dedupe_key` 去重、租约超时回收重排、失败退避重试 |
| 内嵌定时调度器 | 随 Web 启动线程 | 每分钟扫描提醒/简报/周期任务/主动接话，可用 `AGENT_SCHEDULER_ENABLED=0` 关闭；支持 cron 跑 `scripts/agent_scheduler.py --once --drain` |
| 健康检查与诊断 | `/healthz`、`/readyz`、`scripts/diagnostics/api_perf_check.py` | 存活探针与含数据库探测的就绪探针 |
| 部署与 HTTPS 脚本 | `scripts/start.sh`、`install-service.sh`、`setup-https-selfsigned.sh`、`setup-https-sslip.sh` | 详见 [部署指南](../admin/deployment.md)、[HTTPS 运维](../admin/https-self-signed.md) |

---

## 附一：键盘快捷键完整表

| 快捷键 | 作用 | 生效范围 |
|---|---|---|
| `Ctrl/⌘ + K` | 打开/关闭命令面板 | 全站 |
| `Ctrl/⌘ + /` | 打开快捷键帮助表 | 全站（输入框内也可按） |
| `Ctrl/⌘ + N` | 新建文章 | 首页 / 后台 |
| `Ctrl/⌘ + Shift + N` | 快速记事 | 全站 |
| `Esc` | 关闭弹窗 / 退出预览 | 全站 |
| `Ctrl/⌘ + S` | 保存文章 | 博客编辑器 |
| `Ctrl/⌘ + Shift + S` | 保存草稿 | 博客编辑器 |
| `Ctrl/⌘ + P` | 切换预览 | 博客编辑器 |
| `Ctrl/⌘ + Shift + T` | AI 生成标签 | 博客编辑器 |
| `Ctrl/⌘ + B` / `I` / `U` | 加粗 / 斜体 / 下划线 | Quill 编辑器内（原生支持） |
| `Ctrl/⌘ + D` | 插入当前日期 | 博客编辑器 |
| `Ctrl/⌘ + Shift + K` | 插入代码 | 博客编辑器 |
| `Ctrl/⌘ + Alt + L` / `O` | 无序列表 / 有序列表 | 博客编辑器 |
| `Ctrl/⌘ + Enter` | 发送副驾驶消息 | 博客 AI 副驾驶输入框 |

## 附二：配置前置汇总

| 想用的能力 | 必须准备什么 | 去哪里配 |
|---|---|---|
| 基础博客/知识库/随记/搜索 | 无（开箱即用） | 直接启动使用 |
| AI 对话、副驾驶、简报、改写工具 | 配置 AI 供应商 + API Key + 启用 AI；伴侣类功能另需在伴侣设置开启 | `/admin/ai/configure`；伴侣开关在 `/admin/companion` |
| 个人伴侣对话、记忆、主动接话 | AI 对话模型已配置 + 伴侣 `enabled=True`（默认只读公开已发布博客） | `/admin/companion` 或 `/api/companion/settings` |
| 模型分层（快/对话/推理模型分开省钱提速） | 各供应商下可用模型名 | `/agent` →「智能体设置」→「模型分层与语音识别」或「对话与人设」 |
| 多模态看图 | 支持视觉的对话模型；若 `auto` 未识别型号选 `on` | `/agent` →「智能体设置」→「对话与人设」 |
| 语音转文字（速记/语音） | ASR 模型接口可用 + 浏览器 HTTPS（或 localhost）麦克风权限 | `/agent`「模型分层与语音识别」填 `asr_model` / `asr_base_url` |
| 语义搜索 / 编辑器相关推荐 | 启用 Embedding 服务并重建向量索引 | `/admin/ai/configure` Embedding 区块 |
| 手机收到推送 | 配置 Server酱 SendKey / Telegram Token+chat_id / Webhook 并发测试 | `/agent` →「智能体设置」→「定时简报与手机推送」 |
| 定时周期任务/提醒到点自动跑 | Web 进程内嵌调度器开启，或 cron 每分钟跑 `scripts/agent_scheduler.py --once --drain` | 默认随服务启动自动开启（`AGENT_SCHEDULER_ENABLED=1`） |
| Passkey 免密登录 / PWA 安装 / 网页录音 | **HTTPS**（Passkey 还需**域名**而非裸 IP） | 参考 [部署指南](../admin/deployment.md) 与 [自签 HTTPS 手册](../admin/https-self-signed.md) |
| 浏览器 / Safari 扩展采集 | 生成 API Key 并在扩展设置中填入站点地址与 Key | `.venv/bin/flask --app backend.app generate-api-key --username <用户名>`（或 `python3 extensions/browser/generate-api-key.py --username <用户名>`） |

## 附三：最常用的页面入口速查

| 路径 | 页面用途 |
|---|---|
| `/` | 首页信息流 |
| `/agent` | 日常随记、目标与提醒、智能体设置与运行审计 |
| `/companion` | 全屏伴侣对话（多话题、发图、盲评、画像） |
| `/admin/companion` | 伴侣高级设置（开关、阅读范围、画像记忆审计、规则与误读） |
| `/knowledge` | 知识库空间 |
| `/search` | 搜索页（关键词混合检索 / 语义） |
| `/review` | 回顾页（热力图、那年今日、成长周审计） |
| `/admin/` | 后台管理首页 |
| `/admin/ai/configure` `/admin/ai/history` `/admin/ai/catalog` | AI 设置 / 使用历史 / 供应商与模型目录 |
| `/admin/backup` `/admin/site` `/admin/users` | 备份恢复 / 站点与图标设置 / 用户管理 |
| `/login` `/change-password` | 登录（含 Passkey）/ 修改密码与 Passkey 设备管理 |
