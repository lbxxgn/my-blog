# 前端架构说明

本系统前端是**双栈并存**：主站与博客编辑器使用 Jinja2 模板 + Vanilla JS + Quill，知识库独立空间使用 React 19 + BlockNote 的 Vite 应用。两条栈通过共享的后端 API 和统一的编辑器 AI 副驾驶接口协同工作。

## 一、整体构成

| 层 | 传统前端（首页/博客/文章详情/后台） | 新版知识库编辑器（`/knowledge`） |
|---|---|---|
| 模板入口 | `templates/base.html` 及子模板 | `templates/knowledge/` 编辑器模板 + `vite_asset('src/main.tsx')` |
| 源码位置 | `static/js/*.js`、`static/css/*.css` | `frontend/src/**/*.tsx`、`frontend/src/**/*.ts`、`frontend/src/styles/` |
| 技术栈 | 原生 ES（IIFE 挂 `window.XXX` 命名空间）、Quill 2（`static/vendor/quill/`） | React 19.3、BlockNote 0.55（`@blocknote/core` / `@blocknote/react` / `@blocknote/mantine`）、Mantine 9 |
| 构建方式 | 无打包步骤（源码即上线代码） | Vite 8 打包到 `static/frontend/`（不入 git） |
| 缓存控制 | `static_file('js/foo.js')` 生成带 hash 的 `?v=` URL | Vite manifest 读取带 hash 的 `assets/*.js` 与 CSS |

## 二、静态资源版本管理（`static_file` 与 `vite_asset`）

代码在 `backend/bootstrap/assets.py` 和 `backend/utils/asset_version.py`：

1. **`static_file(path)`**：
   - 读取 `static/manifest.json`（由 `scripts/generate_manifest.py` 生成，文件本身在 `.gitignore` 中）里的内容 MD5 前 8 位，拼成 `/static/js/foo.js?v=<hash>`；找不到 manifest 或条目时原样返回路径。
   - **运维与测试注意**：`static/manifest.json` 不入库，本地或服务器改完传统 JS/CSS 后建议跑一次 `.venv/bin/python scripts/generate_manifest.py` 刷新本地指纹，否则旧 `?v=` 参数可能命中浏览器缓存里的旧脚本（功能不更新）。测试中有专门的 `tests/core/test_bootstrap_assets.py` 覆盖 manifest 正常/损坏/缺失行为。
2. **`vite_asset(entry='src/main.tsx')`**：
   - 读取 `static/frontend/.vite/manifest.json`（带 mtime 缓存），返回 `main` 入口对应的 `/static/frontend/assets/<name>-<hash>.js`（以及对应 CSS 资源）。
   - 若 `static/frontend` 尚未构建（例如新克隆代码忘了跑 `./scripts/build-frontend.sh`），知识库编辑器资源无法正确加载，必须先构建。

## 三、模板公共 JS 基础设施

`templates/base.html` 按顺序加载公共脚本，提供全局工具：

- **`window.SB`**：共享工具库（如 `escapeHtml`、`debounce`、`parseServerDate` 等）。
- **`window.AppHttp`**（`static/js/` 中的 HTTP 封装）：统一处理 CSRF Token（`AppHttp.getCsrfToken()` 读 `<meta name="csrf_token">`）、JSON 请求（`postJSON`、`json`、`request`）、超时选项（`timeout: 0` 表示不设客户端超时，用于长模型调用和 SSE 兜底 POST）、`silent` / `acceptErrors` 选项与未登录 401 处理。
- **快捷键体系（`static/js/shortcuts.js`）**：
  - `shortcutHandler.register(combo, handler, desc, { allowInEditable })` 统一注册，区分 macOS `⌘` 与 `Control`（避免 `ctrlKey` 同时触发问题）；
  - 全局快捷键：`mod+k`（命令面板，`allowInEditable: true` 输入框内也能唤起）、`mod+/`（快捷键帮助）；
  - 编辑器快捷键：`mod+s` 保存（拦截浏览器保存网页弹窗）等。
- **图片灯箱与 PWA**：`lightbox.js`（在灯箱打开时屏蔽单键快捷键防误触）、`static/sw.js` Service Worker（离线兜底、缓存策略）与 manifest。

## 四、博客 Quill 编辑器与副驾驶前端结构

编辑器页面 `templates/admin/editor.html` 的脚本加载顺序（**顺序很重要**）：

1. `vendor/quill/quill.js` → `js/editor.js`（初始化 Quill、挂载 `window.quill`、`window.insertEditorHtml(html, index)`、`window.setQuillHtml`、`window.generateAITags` 等编辑器能力）；
   - `js/editor-image-drag.js` 提供图片拖拽排版：富文本 Quill 内直接拖图换位（独占一行的图移走后不留空段落）；另含「按配图建议一键摆图」按钮（调 `/admin/auto-arrange-images` 纯代码按提示顺序摆图并去提示），以及本地文件拖入/上传按落点或最后光标索引插入（不再默认插顶部 0）。伪 Markdown（内部是 HTML 标签）博客在编辑页 GET 时自动转为干净 HTML 富文本展示，保存后才落库。Markdown / HTML 源码模式的预览区支持 HTML5 拖放落点线与「点选图片→点目标位置」放置。预览数据来自 `/admin/preview-blocks`（`backend/utils/source_blocks.py` 按源文块区间渲染安全 HTML），落点通过 `/admin/move-image` 纯源文变换回写 textarea（不落库），保证预览块与源文位置一一对应。
2. **`js/editor-copilot.js`**（统一副驾驶适配器 `window.EditorCopilot` 与 `window.runEditorCopilot`）；
3. `js/draft-sync.js`（多设备草稿本地/服务端同步与冲突事件 `draftsync:status`）；
4. `js/editor-workbench.js`（写作助手 dock 面板切换、`initAiOrganizer` 整理建议卡、草稿健康、图片工作台与相关推荐面板）；
5. `js/editor-page.js`（发布/保存/改密级交互，以及走 `EditorCopilot.run` 的 `generateAITitle`、`generateAISummary`、`continueAIWriting`、`restructureAIContent`、`generateAIRecommendations`）；
6. `admin-editor-page.js`（后台编辑器其它增强）。

### 统一副驾驶前端契约（两套编辑器一致）

- 请求 `POST /api/agent/copilot`（带 `X-CSRFToken`）payload：
  - `surface`（`'blog_quill'` 或 `'knowledge_blocknote'`）、`preset`（预设 key 或 `'chat'`）、`prompt`（自由指令）；
  - `title`、`content`、`content_format`（`'html'|'markdown'`）、`selection_text`；
  - `category_id`、`tags`（数组或逗号串）、`categories`（`[{id,name}]` 供分类选择校验）、`post_id`、`history`（最近 6 条 `{role, content}`）。
- 响应字段（供两个前端各自适配渲染）：
  - `reply`（给用户看的自然语言说明）、`tool_trace`（`[{name, ok, summary}]` 步骤轨迹）；
  - `edit_proposal`（`{mode, content, format, note}`）与展平快捷字段 `result_text`（纯文本/Markdown）、`result_html`（博客清洗后的 HTML）、`edit_mode`；
  - `suggestion`（`{title, summary, tags, category:{id,name}, content_type, source:'agent'}`，供整理建议卡直接复用）；
  - `tags`、`suggested_title`、`recommendations`（`[{id, title, url, excerpt}]`）、`usage`、`model`、`vision_used`、`latency_ms`。

### 博客侧前端适配要点

- `editor-copilot.js` 捕获选区用 `quill.getSelection(false)`（**不抢编辑器焦点**，因为用户刚在副驾驶文本框打字）。
- 应用 HTML 到 Quill 后必须同步隐藏字段 `#content.value = quill.root.innerHTML` 并派发 `window` 事件 `'editor:content-change'` 与 `'editor:images-updated'`，这样草稿同步、字数/图片统计与自动整理状态才能立即联动。
- 只读预览与提案卡用 `textContent`（文本）或服务器已清洗的 `result_html`（`render_html` 经过 bleach 白名单，去 `<script>` 和事件属性）写入，绝不把未经处理的模型原文赋给 `innerHTML`。

## 五、知识库 React 应用结构（`frontend/src/`）

- 入口 `src/main.tsx` → `src/KbEditorApp.tsx`：
  - 管理标题、分类、标签、发布状态、自动保存（`src/hooks/useAutoSave.ts` 配 `src/lib/api.ts` 的 `autoSaveDoc` / `saveDoc`，草稿冲突见 `useAutoSave.test.tsx`）与右侧面板切换（`toc` / `ai` / `meta` / `related`）；
  - `src/components/KbBlockNoteEditor.tsx`：封装 BlockNote 编辑器实例创建、初始 Markdown 转 Block（`tryParseMarkdownToBlocks` + `replaceBlocks`）与变更回调。
- **副驾驶组件 `src/components/AiPanel.tsx`**：
  - 通过 `src/lib/api.ts` 的 `runAgentCopilot(body, csrfToken, url='/api/agent/copilot')`（底层 `postJson` 抛错处理）调用统一接口；旧的 `organizeContent` / `generateSummary` / `continueWriting` 单轮函数已从前端移除。
  - 编辑器块应用使用 BlockNote 类型化 API：
    - `blocks = await editor.tryParseMarkdownToBlocks(md)`；
    - 追加末尾 `editor.insertBlocks(blocks, lastBlock.id, 'after')`；
    - 插入开头 `editor.insertBlocks(blocks, firstBlock.id, 'before')`；
    - 光标处插入 `editor.getTextCursorPosition().block`；
    - 替换选区 `editor.getSelection()` 返回 `{ blocks }` 时 `editor.replaceBlocks(sel.blocks, blocks)`；
    - 替换全文 `editor.replaceBlocks(editor.document, blocks)`（调用前 `window.confirm` 确认）。
- **类型约束**：`frontend/tsconfig.json` 开启 `strict: true`、`noUnusedLocals: true`、`noUnusedParameters: true`。新增类型请用 `import type { ... }` 导入纯接口，未使用的解构参数不要写进参数列表。

### 前端测试与构建命令

```bash
cd frontend
npm ci          # CI 与干净环境安装
npm test        # vitest run（jsdom 环境跑 api.test.ts / useAutoSave.test.tsx / AiPanel.test.tsx）
npm run build   # tsc && vite build，输出到 ../static/frontend（包含 .vite/manifest.json）
```

仓库根目录封装脚本 `./scripts/build-frontend.sh`：在 `frontend/package-lock.json` 或依赖变化时才重新 `npm ci` 再构建，CI 的 `backend` 任务会在跑 `make check` 前调用它（因为后端部分模板/路由测试依赖 Vite manifest 存在），`frontend` 任务单独跑 `npm test` 与 `npm run build` 并断言 `static/frontend/.vite/manifest.json` 存在。

## 六、CSS 规范与样式检查

- 样式分散在 `static/css/` 各页面 CSS 中；部分页面组件在 `<style>` 标签里写专属样式（如 `templates/agent.html` 的 `.agent-*`）。
- **硬性规则**：同一 CSS 文件中不允许出现重复选择器（历史坑见 `css_clean.py` 头部说明）。
- 检查命令：`make css-check`（即 `.venv/bin/python scripts/css_clean.py --check static/css/*.css`）。添加新样式请直接改已有规则或起新的类名（工具类可用 `[hidden]` 与 `[hidden]{display:none}` 组合，注意自定义 `display:flex/grid` 的容器要补一条 `.xxx[hidden]{display:none}`，否则作者样式里的 `display:flex` 会覆盖浏览器 UA 默认的 `[hidden]` 隐藏效果）。

## 七、统一速记弹窗与伴侣聊天前端

- **统一速记弹窗 `mobile-editor.js`**：虽然文件名带 `mobile`，对所有登录用户在桌面（`@media (min-width: 769px)` 居中弹窗）和手机上都渲染（`#mobileEditorPanel`、`#mobileEditorAccessSeg`、`#mobileEditorPublish`、`#mobileEditorVoiceBtn`）。暴露 `window.openMobileEditor()` 与 `window.MobileEditor`，保存私密随记后派发 `window` 事件 `'quicknote:saved'`（`/agent` 页监听该事件刷新时间线）。可见范围偏好键 `'mobile_editor_access_pref'` 存在 `localStorage`（与草稿键 `mobile_editor_draft` 分开）。
- **伴侣聊天 `companion.js` 与 `companion-chat.js`**：
  - `companion.js` 暴露 `window.Companion`（`request`、`jsonOptions`、`renderMessages`、`appendMessageNode`、`toast`、`element` 等），负责把持久化的 `messages` 渲染成气泡、来源折叠、记忆小注、工具操作卡片与反馈条。
  - `companion-chat.js` 暴露 `window.CompanionChat.mount(root)`，管理发送、SSE 流式读取（`response.body.getReader()` + 兼容 CRLF 的多行 `data:` 分块解析）、停止按钮与实时工具步骤轨迹、话题下拉切换和「🖼️ 发图」上传预览。流式过程用服务端 `delta.html` 渲染 Markdown；`done` 后以持久化 `data.messages` 重绘。断流或 `error` 时**不再清空半截内容或回退重发非流式请求**，而是保留气泡与草稿、轮询 GET 对账后台结果，并提供同步/接着写完/重试按钮。
