# Simple Blog API 文档

**版本**: v2.5
**最后更新**: 2026-12-25
**基础URL**: `http://your-domain.com`

---

## 📋 目录

- [系统健康检查](#系统健康检查)
- [认证](#认证)
- [Passkey 认证](#passkey-认证)
- [文章API](#文章api)
- [分类与标签API](#分类与标签api)
- [评论API](#评论api)
- [搜索API](#搜索api)
- [回顾API](#回顾api)
- [卡片 API](#卡片-api)
- [用户管理API](#用户管理api)
- [知识库API](#知识库api旧版插件卡片-api)
- [AI功能API](#ai功能api)
- [文件上传API](#文件上传api)
- [草稿API](#草稿api)
- [新知识空间API](#知识空间-api)
- [工具API](#工具api)
- [个人伴侣 API](#个人伴侣-api)
- [个人智能体平台 API（`/api/agent/*`）](#个人智能体平台-apiapiagent)

---

## 🩺 系统健康检查

无需认证，供 systemd/负载均衡/监控探活使用。

### 存活检查

```
GET /healthz
```

返回 `200` 表示进程可响应，不访问数据库。

### 就绪检查

```
GET /readyz
```

返回 `200` 表示数据库可连接且基础表已初始化；不可用时返回 `503`。

```bash
curl -fsS http://127.0.0.1:5001/healthz
curl -fsS http://127.0.0.1:5001/readyz
```

---

## 🔐 认证

大部分API端点需要用户登录。使用Session Cookie进行认证。

### 登录

```http
POST /login
Content-Type: application/x-www-form-urlencoded
```

**请求参数：**
| 参数 | 类型 | 必需 | 说明 |
|------|------|------|------|
| username | string | 是 | 用户名 |
| password | string | 是 | 密码 |
| remember_device | string | 否 | 记住设备（"1"/"true"） |

**响应说明：**
- 成功时返回 HTTP 302 重定向到 `/admin`（或请求中安全的 `next` 参数）
- 失败时重新渲染登录页面
- 此端点返回 HTML 页面，不是 JSON

### 登出

```http
GET /logout
```

清除会话并跳转首页（导航链接触发，非 JSON API）。

### 修改密码

```http
POST /change-password
```

**请求参数：**
| 参数 | 类型 | 必需 | 说明 |
|------|------|------|------|
| current_password | string | 是 | 当前密码 |
| new_password | string | 是 | 新密码（至少10位） |
| confirm_password | string | 是 | 确认密码 |

---

## 🔑 Passkey 认证

无密码登录支持，使用 WebAuthn 标准。

### 开始注册 Passkey

```http
POST /passkeys/register/begin
```

**需要认证**: 是

**响应示例：**
```json
{
  "success": true,
  "options": {
    "rp": {
      "name": "Simple Blog",
      "id": "localhost"
    },
    "user": {
      "id": "...",
      "name": "username",
      "displayName": "username"
    },
    "challenge": "...",
    "pubKeyCredParams": [...]
  }
}
```

### 完成 Passkey 注册

```http
POST /passkeys/register/finish
```

**需要认证**: 是

**请求参数：**
```json
{
  "credential": {...},
  "device_name": "我的 iPhone"
}
```

**响应示例：**
```json
{
  "success": true,
  "message": "快捷登录已启用"
}
```

### 开始 Passkey 登录

```http
POST /passkeys/authenticate/begin
```

**响应示例：**
```json
{
  "success": true,
  "options": {
    "challenge": "...",
    "rpId": "localhost",
    "allowCredentials": [...]
  }
}
```

### 完成 Passkey 登录

```http
POST /passkeys/authenticate/finish
```

**请求参数：**
```json
{
  "credential": {...},
  "remember_device": true
}
```

**响应示例：**
```json
{
  "success": true,
  "redirect": "/admin"
}
```

### 获取 Passkey 列表

```http
GET /passkeys
```

**需要认证**: 是

**响应示例：**
```json
{
  "success": true,
  "passkeys": [
    {
      "id": 1,
      "device_name": "iPhone 13",
      "credential_device_type": "multi_device",
      "credential_device_type_label": "可同步设备",
      "backup_state": true,
      "created_at": "2026-03-01T10:00:00",
      "last_used_at": "2026-03-19T15:30:00"
    }
  ]
}
```

### 删除 Passkey

```http
DELETE /passkeys/{passkey_id}
```

**需要认证**: 是

---

## 📝 文章API

### 获取文章列表（游标分页）

```http
GET /api/posts?cursor={timestamp}&per_page={20}&category_id={1}
```

**查询参数：**
| 参数 | 类型 | 必需 | 默认值 | 说明 |
|------|------|------|--------|------|
| cursor | string | 否 | - | 基于时间的游标 |
| per_page | int | 否 | 20 | 每页数量（10/20/40/80） |
| category_id | int | 否 | - | 分类筛选 |

**响应示例：**
```json
{
  "success": true,
  "posts": [
    {
      "id": 123,
      "title": "文章标题",
      "content": "<p>文章内容</p>",
      "excerpt": "摘要内容",
      "author": "作者名",
      "created_at": "2026-03-16T10:30:00",
      "updated_at": "2026-03-16T10:30:00",
      "category_id": 1,
      "category_name": "技术",
      "tags": ["Python", "Flask"],
      "image_urls": ["/static/uploads/optimized/xxx_medium.webp"],
      "access_level": "public"
    }
  ],
  "next_cursor": "2026-03-15T08:00:00",
  "has_more": true,
  "per_page": 20
}
```

### 获取文章详情

```http
GET /post/{post_id}
```

**路径参数：**
| 参数 | 类型 | 说明 |
|------|------|------|
| post_id | int | 文章ID |

### 验证文章密码

```http
POST /post/{post_id}/verify-password
```

**请求参数：**
```json
{
  "password": "文章访问密码"
}
```

**响应示例：**
```json
{
  "success": true,
  "message": "密码验证成功",
  "redirect": "/post/123"
}
```

### 沉淀文章到知识库

```http
POST /post/{post_id}/precipitate
```

**需要认证**: 是

**请求参数：**
```json
{
  "category_id": 1
}
```

**响应示例：**
```json
{
  "success": true,
  "doc_id": 456,
  "redirect": "/knowledge/doc/456"
}
```

### 添加文章

```http
POST /admin/new
```

**需要认证**: 是

**请求参数：**
| 参数 | 类型 | 必需 | 说明 |
|------|------|------|------|
| title | string | 是 | 文章标题 |
| content | string | 是 | 文章内容（HTML） |
| category_id | int | 否 | 分类ID |
| tags | string | 否 | 标签（逗号分隔） |
| is_published | bool | 否 | 是否发布 |
| access_level | string | 否 | 访问控制：public/login/password/private |
| access_password | string | 否 | 访问密码 |
| allow_comments | bool | 否 | 是否允许评论 |

### 编辑文章

```http
POST /admin/edit/{post_id}
```

**需要认证**: 是

**请求参数：** 同添加文章

### 删除文章

```http
POST /admin/delete/{post_id}
```

**需要认证**: 是

### 文章归档

```http
GET /archive?days={7}&year={2026}&month={3}
```

**查询参数：**
| 参数 | 类型 | 说明 |
|------|------|------|
| days | int | 最近N天（7/30/90/365） |
| year | int | 年份 |
| month | int | 月份 |

### 导入数据

#### 导入 JSON
```http
POST /admin/import/json
Content-Type: multipart/form-data
```

**请求参数：**
| 参数 | 类型 | 必需 | 说明 |
|------|------|------|------|
| file | file | 是 | 导出的 JSON 文件 |

#### 导入 Markdown
```http
POST /admin/import/markdown
Content-Type: multipart/form-data
```

**请求参数：**
| 参数 | 类型 | 必需 | 说明 |
|------|------|------|------|
| file | file | 是 | Markdown 文件或 ZIP 包 |
| category_id | int | 否 | 默认分类 |

### 导出数据

#### 导出 JSON
```http
GET /admin/export/json
```

**响应：** 下载 `blog_export_YYYYMMDD_HHMMSS.json`。

#### 导出 Markdown
```http
GET /admin/export/markdown
```

### 将文章转为知识库文档

```http
POST /post/{post_id}/precipitate
```

**需要认证**: 是（仅允许沉淀 `access_level='public'` 的文章；非公开文章返回 403）

将公开博客文章沉淀为当前用户自己的知识库文档（按当前用户 + 来源幂等更新本人副本，不覆盖他人沉淀结果），返回文档 ID 与跳转地址。

**响应示例：**
```json
{
  "success": true,
  "redirect": "/knowledge/doc/456"
}
```
```

### 获取我的文章（移动端）

```http
GET /mobile/my-posts?tab={published}&page={1}
```

**需要认证**: 是

**查询参数：**
| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| tab | string | published | published/drafts |
| page | int | 1 | 页码 |
| per_page | int | 10 | 每页数量（5/10/20/40） |

**响应示例：**
```json
{
  "success": true,
  "tab": "published",
  "posts": [
    {
      "id": 123,
      "title": "文章标题",
      "content": "...",
      "is_published": true,
      "created_at": "2026-03-19T10:00:00"
    }
  ],
  "page": 1,
  "total": 25,
  "total_pages": 3
}
```

### 批量操作

#### 批量更新分类

```http
POST /admin/batch-update-category
```

**需要认证**: 是

**请求参数：**
```json
{
  "post_ids": [1, 2, 3],
  "category_id": 5
}
```

#### 批量删除

```http
POST /admin/batch-delete
```

**需要认证**: 是

#### 批量发布/取消发布

```http
POST /admin/batch-publish
```

**需要认证**: 是

**请求参数：**
```json
{
  "post_ids": [1, 2, 3],
  "publish": true
}
```

#### 批量添加标签

```http
POST /admin/batch-add-tags
```

**需要认证**: 是

**请求参数：**
```json
{
  "post_ids": [1, 2, 3],
  "tags": ["Python", "Flask"]
}
```

#### 批量更新访问权限

```http
POST /admin/batch-update-access
```

**需要认证**: 是

**请求参数：**
```json
{
  "post_ids": [1, 2, 3],
  "access_level": "password",
  "access_password": "mypassword"
}
```

---

## 🏷️ 分类与标签API

### 获取所有分类

```http
GET /admin/categories
```

### 创建分类

```http
POST /admin/categories/new
```

**请求参数：**
```json
{
  "name": "分类名称"
}
```

### 删除分类

```http
POST /admin/categories/{category_id}/delete
```

### 获取所有标签

```http
GET /admin/tags
```

### 创建标签

```http
POST /admin/tags/new
```

**请求参数：**
```json
{
  "name": "标签名称"
}
```

### 删除标签

```http
POST /admin/tags/{tag_id}/delete
```

### 评论管理列表

```http
GET /admin/comments
```

**需要认证**: 是

---

## 💬 评论API

### 添加评论

```http
POST /post/{post_id}/comment
```

**请求参数：**
| 参数 | 类型 | 必需 | 说明 |
|------|------|------|------|
| author_name | string | 是 | 评论者姓名 |
| author_email | string | 否 | 评论者邮箱 |
| content | string | 是 | 评论内容 |

**响应示例：**
```json
{
  "success": true,
  "message": "评论提交成功"
}
```

### 切换评论状态

```http
POST /admin/comments/{comment_id}/toggle
```

**需要认证**: 是

### 删除评论

```http
POST /admin/comments/{comment_id}/delete
```

**需要认证**: 是

---

## 🔍 搜索API

### 全文搜索

```http
GET /search?q={keyword}&page={1}&per_page={20}
```

**查询参数：**
| 参数 | 类型 | 必需 | 默认值 | 说明 |
|------|------|------|--------|------|
| q | string | 是 | - | 搜索关键词 |
| page | int | 否 | 1 | 页码 |
| per_page | int | 否 | 20 | 每页数量 |

### 统一搜索

```http
GET /api/search/all?q={keyword}&limit={6}
```

**需要认证**: 是（登录）

跨文章（已发布博客）、知识文档的分组搜索，供命令面板使用。

**查询参数：**
| 参数 | 类型 | 必需 | 默认值 | 说明 |
|------|------|------|--------|------|
| q | string | 是 | - | 搜索关键词（空则返回全空） |
| limit | int | 否 | 6 | 每组返回上限 |

**响应示例：**
```json
{
  "posts": [{"id": 1, "type": "post", "title": "...", "url": "/post/1", "excerpt": "...", "date": "..."}],
  "cards": [{"id": 3, "title": "...", "excerpt": "...", "tags": ["..."], "url": null}],
  "docs": [{"id": 4, "title": "...", "url": "/knowledge/doc/4", "excerpt": "..."}],
  "annotations": [{"id": 2, "card_id": 3, "text": "...", "note": "...", "source_url": "..."}]
}
```

**错误响应：** 未登录 401

### 语义搜索

```http
GET /api/search/semantic?q={keyword}&limit={20}
GET /search?source=semantic&q={keyword}
```

**需要认证**: 是（登录）

按向量语义相似度搜索，结果按 score 降序。需先在 AI 设置页配置 Embedding 服务（见 [个人效率功能说明](../user-guide/search-and-review.md)）。

**响应示例：** `{"posts": [{..., "score": 0.95}], "cards": [...], "docs": [...]}`

**错误响应：**
- `400 {"error": "embedding_not_configured"}` - 未配置 Embedding 服务
- `502 {"error": "embedding_api_error", "detail": "..."}` - Embedding API 调用失败

### 相关推荐

```http
POST /api/related
```

**需要认证**: 是（登录）

根据给定文本推荐语义相关的文章/文档，用于编辑器「相关」面板。

**请求体：**
```json
{"text": "要分析的文本（≥20 字符）", "exclude_type": "post", "exclude_id": 1, "limit": 8}
```

**响应示例：** `{"items": [{"source_type": "doc", "source_id": 4, "title": "...", "excerpt": "...", "url": "/knowledge/doc/4", "score": 0.995}]}`

**错误响应：** `400 {"error": "text_too_short" | "embedding_not_configured"}`

---

## 🔄 回顾API

回顾功能页面为 `GET /review`（HTML，需登录）。相关接口：

### 那年今日

```http
GET /api/review/today
```

返回当前用户历年今天（本地时区月日匹配、年份早于今年）的文章，按年份倒序。

### 写作热力图数据

```http
GET /api/review/activity?days={371}
```

**查询参数：**
| 参数 | 类型 | 必需 | 默认值 | 说明 |
|------|------|------|--------|------|
| days | int | 否 | 371 | 统计天数（热力图建议 371 = 53 周） |

**响应示例：** `{"2026-09-24": 3, "2026-09-25": 1}`

### 每周回顾列表

```http
GET /api/review/weekly
```

返回当前用户已生成的每周回顾文档（知识空间「每周回顾」分类）列表。

### 生成本周回顾

```http
POST /api/review/weekly/generate
```

**需要认证**: 是；**速率限制**: 10次/小时

异步生成（后台线程执行，AI 生成约需 1 分钟内）。本周已生成时返回 `200 {"status": "exists", ...}`；正常受理返回 `202`。

### 生成状态轮询

```http
GET /api/review/weekly/status
```

**响应示例：** `{"running": false, "last_result": "ok"}`

### 定时任务 CLI

```bash
# 项目根目录、虚拟环境激活后执行
.venv/bin/flask --app backend.app weekly-review
```

对所有开启 AI 的用户逐个生成本周回顾（幂等），供 crontab 调用。

---

## ⚡ 卡片 API（已下线）

> 自迁移 `040` 统一内容模型起，`/knowledge_base/api/cards`、`/api/cards`、`/api/card/*` 及卡片合并/转文章接口已全部移除（返回 `404`）。浏览器扩展采集内容统一进入知识库，见下方「知识库 API（扩展采集）」。

---

## 👥 用户管理API

### 创建用户

```http
POST /admin/users/new
```

**需要认证**: 是（仅管理员）

**请求参数：**
```json
{
  "username": "newuser",
  "password": "SecurePassword123",
  "role": "author"
}
```

**角色选项：**
- `admin`: 管理员
- `editor`: 编辑
- `author`: 作者

### 编辑用户

```http
POST /admin/users/{user_id}/edit
```

### 删除用户

```http
POST /admin/users/{user_id}/delete
```

### 用户列表

```http
GET /admin/users
```

**需要认证**: 是（仅管理员）

---

## 📚 知识库 API（扩展采集）

> 注意：以下端点的规范路径在 `/knowledge_base` 前缀下，其中浏览器扩展端点已豁免 CSRF 保护（使用 API Key 认证）。
> 兼容旧客户端，另外提供**根路径别名** `/api/plugin/validate`、`/api/plugin/submit`、`/api/plugin/recent`，当前浏览器扩展/Safari 扩展即调用根路径。原 `/api/cards/*`、`/api/plugin/sync-annotations`、`/api/plugin/annotations` 已下线（404）。

### 浏览器扩展 API

#### 验证 API Key

```http
POST /knowledge_base/api/plugin/validate
```

**认证**: API Key（`X-API-Key` 请求头）或 Session

**响应示例：**
```json
{
  "success": true,
  "user_id": 1
}
```

密钥无效或缺失时返回 `401`：`{"success": false, "error": "Invalid or missing API key"}`

#### 提交网页采集到知识库

```http
POST /knowledge_base/api/plugin/submit
```

**认证**: API Key（`X-API-Key` 请求头）或 Session

**请求参数：**
```json
{
  "title": "页面标题",
  "content": "选中文本或正文（支持纯文本 / Markdown / HTML，入库统一为 Markdown）",
  "source_url": "https://example.com/page",
  "tags": ["tag1", "tag2"],
  "remark": "可选备注",
  "category_id": null,
  "dedupe_mode": "merge",
  "annotation_type": "capture"
}
```

- 默认直接进入知识库分类「资料卡片（外部收藏素材）」（`space='knowledge'`，固定 slug `external-collections` 定位；也可传 `category_id` 指定其他知识库空间分类）。
- 来源网址写入独立的 `posts.source_url` 列（自动去掉 `#锚点`），`tags` 写入正式标签关联；不会进入公开博客。
- **同 URL 合并**：默认 `dedupe_mode="merge"`，同一网页再次采集会追加到已有的同 `source_url` 知识库文档（优先目标目录，已被用户移动到其他知识库目录的文档也继续在原处追加，且绝不覆盖已有标题与正文；完全相同的选段幂等不重复追加）。传 `"dedupe_mode": "new"` 可每次新建一篇。
- 旧参数 `create_as_post` 已废弃：即便传 `true` 也统一落入知识库，并在响应 `deprecated` 字段中说明。

**响应示例：**
```json
{
  "success": true,
  "id": 123,
  "doc_id": 123,
  "type": "knowledge",
  "content_kind": "knowledge",
  "url": "/knowledge/doc/123",
  "category_id": 45,
  "category_name": "资料卡片（外部收藏素材）",
  "created": true,
  "merged": false,
  "is_published": true,
  "message": "已保存到知识库「资料卡片（外部收藏素材）」"
}
```

#### 获取最近采集

```http
GET /knowledge_base/api/plugin/recent?limit={10}
```

**认证**: API Key 或 Session

**响应示例：** `items` 为最新知识库采集文档列表（同时提供 `cards` 别名兼容未刷新的旧版扩展弹窗）。
```json
{
  "success": true,
  "items": [
    {
      "id": 123,
      "doc_id": 123,
      "title": "标题",
      "content": "干净正文 Markdown",
      "tags": ["tag1"],
      "source_url": "https://example.com/page",
      "category_id": 45,
      "url": "/knowledge/doc/123",
      "created_at": "2026-12-30 07:00:00"
    }
  ],
  "cards": [],
  "count": 1
}
```
（注：上例 `"cards": []` 为紧凑示意，实际返回与 `items` 内容相同。）

#### 已弃用的页面路由

以下旧版页面路由现已重定向或废弃，建议使用新的 `/knowledge/*` 空间：

- `GET /knowledge_base/timeline` → 重定向到 `/knowledge/`
- `GET /knowledge_base/incubator` → 重定向到 `/knowledge/`
- `GET/POST /knowledge_base/quick-note` → GET 重定向到日常随记页 `/agent`；POST 兼容创建一条日常随记（`posts(type='note')`，默认私密），JSON 返回 `post_id` 与 `/post/<id>` 链接

## 📖 知识空间 API

> 新版独立知识空间，URL 前缀为 `/knowledge`。需要登录（Session Cookie）。

### 目录树与页面

#### 知识库首页
```http
GET /knowledge/
```

#### 分类详情
```http
GET /knowledge/category/{category_id}
```

#### 文档详情
```http
GET /knowledge/doc/{doc_id}
```

#### 知识库内搜索
```http
GET /knowledge/search?q={keyword}
```

### 文档管理

#### 新建文档
```http
GET/POST /knowledge/doc/new
```

**POST 请求参数：**
| 参数 | 类型 | 必需 | 说明 |
|------|------|------|------|
| title | string | 是 | 文档标题 |
| content | string | 是 | Markdown 内容 |
| category_id | int | 是 | 所属目录 |
| tags | string | 否 | 逗号分隔标签 |
| sort_order | int | 否 | 排序值 |
| is_published | bool | 否 | 是否发布 |

#### 编辑文档
```http
GET/POST /knowledge/doc/{doc_id}/edit
```

#### 删除文档
```http
POST /knowledge/doc/{doc_id}/delete
```

### 目录管理

#### 新建目录
```http
POST /knowledge/category/new
```

**请求参数：**
| 参数 | 类型 | 必需 | 说明 |
|------|------|------|------|
| name | string | 是 | 目录名称 |
| parent_id | int | 否 | 父目录 ID（空为根目录） |
| icon | string | 否 | 图标 |
| description | string | 否 | 描述 |

#### 删除目录
```http
POST /knowledge/category/{category_id}/delete
```

#### 拖拽排序/移动目录
```http
POST /knowledge/reorder
```

**请求参数：**
| 参数 | 类型 | 必需 | 说明 |
|------|------|------|------|
| type | string | 是 | `category` 或 `doc` |
| id | int | 是 | 被移动项 ID |
| parent_id | int/空 | 否 | 新父级 ID（空为根目录） |
| sort_order | int | 是 | 新排序值 |

### 编辑器辅助接口

#### 编辑器内图片上传
```http
POST /knowledge/doc/upload-image
Content-Type: multipart/form-data
```

**请求参数：**
| 参数 | 类型 | 必需 | 说明 |
|------|------|------|------|
| file | file | 是 | 图片文件 |

**响应示例：**
```json
{
  "success": true,
  "url": "/static/uploads/images/20260629-abc123.png",
  "filename": "20260629-abc123.png"
}
```

#### 自动保存草稿
```http
POST /knowledge/doc/{doc_id}/autosave
```

**请求参数：**
```json
{
  "title": "文档标题",
  "content": "Markdown 内容"
}
```

#### 获取最新草稿
```http
GET /knowledge/doc/{doc_id}/draft
```

**响应示例：**
```json
{
  "success": true,
  "draft": {
    "title": "草稿标题",
    "content": "草稿内容",
    "updated_at": "2026-06-29T10:00:00"
  }
}
```

## 🤖 AI功能API

### 生成标签

```http
POST /admin/ai/generate-tags
```

**需要认证**: 是

**请求参数：**
```json
{
  "title": "文章标题",
  "content": "文章内容",
  "post_id": 123
}
```

**响应示例：**
```json
{
  "success": true,
  "tags": ["Python", "Flask", "Web开发"],
  "tokens_used": 250,
  "model": "gpt-3.5-turbo",
  "cost": 0.0001
}
```

### 生成标题

```http
POST /admin/ai/generate-title
```

**需要认证**: 是

**请求参数：**
```json
{
  "content": "文章内容"
}
```

**响应示例：**
```json
{
  "success": true,
  "title": "生成的标题",
  "tokens_used": 120
}
```

### 生成摘要

```http
POST /admin/ai/generate-summary
```

**需要认证**: Is

**请求参数：**
```json
{
  "title": "文章标题",
  "content": "文章内容",
  "max_length": 200
}
```

### 推荐相关文章

```http
POST /admin/ai/recommend-posts
```

**需要认证**: 是

**请求参数：**
```json
{
  "post_id": 123,
  "title": "文章标题",
  "content": "文章内容",
  "max_recommendations": 3
}
```

**响应示例：**
```json
{
  "success": true,
  "recommendations": [
    {"post_id": 100, "title": "相关文章1", "relevance": 0.85},
    {"post_id": 101, "title": "相关文章2", "relevance": 0.78}
  ],
  "tokens_used": 300
}
```

### 续写文章

```http
POST /admin/ai/continue-writing
```

**需要认证**: 是

**请求参数：**
```json
{
  "title": "文章标题",
  "content": "现有内容",
  "continuation_length": 500
}
```

### 内容整理建议

```http
POST /admin/ai/organize-content
```

**需要认证**: 是

**请求参数：**
```json
{
  "title": "当前标题",
  "content": "内容",
  "categories": [{"id": 1, "name": "技术"}]
}
```

**响应示例：**
```json
{
  "success": true,
  "suggestion": {
    "title": "更好的标题",
    "summary": "内容摘要...",
    "tags": ["标签1", "标签2"],
    "content_type": "knowledge",
    "category": {"id": 1, "name": "技术"},
    "source": "ai",
    "tokens_used": 150
  }
}
```

### AI 配置（选择供应商与模型）

```http
GET /admin/ai/configure
```

**需要认证**: 是

获取 AI 设置页面。页面只提供「选择供应商 + 选择模型（+ 可选个人覆盖密钥）」与 Embedding 配置；API 密钥默认读取供应商目录中的密钥，页面不会输出任何明文密钥。

```http
POST /admin/ai/configure
```

**需要认证**: 是

保存当前用户选用的供应商与模型、功能开关、Embedding 或可选个人覆盖密钥。

**请求参数：**
```json
{
  "ai_provider": "deepseek",
  "ai_model": "deepseek-chat",
  "ai_base_url": "",
  "ai_api_key": "",
  "ai_tag_generation_enabled": true
}
```

- `ai_api_key`（可选）：个人覆盖密钥。非空时加密保存在 `users.ai_api_key`，优先于供应商密钥使用；留空不修改；切换供应商时若不传新个人密钥会自动清空旧供应商的个人密钥。
- `clear_ai_api_key: true`：清除个人覆盖密钥，恢复使用供应商目录密钥。
- 若所选供应商声明 `requires_base_url` 且未填 `ai_base_url`，返回 `400`；`ai_base_url` 经过 SSRF 校验。

### AI 供应商目录管理（仅管理员）

供应商密钥统一在供应商上维护（每个供应商一份密钥，所有模型共用）：

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/admin/ai/catalog` | 供应商列表页（含「新增供应商」弹窗，字段含 API 密钥） |
| GET | `/admin/ai/catalog/data` | 目录 JSON（仅含 `has_api_key` 与 `api_key_masked`，不含明文密钥） |
| POST | `/admin/ai/catalog/providers` | 新增供应商；`api_key` 可选，非空加密写入 `ai_providers.api_key` |
| PUT / POST | `/admin/ai/catalog/providers/<id>` | 编辑供应商；传非空 `api_key` 更新密钥，留空保持不变，传 `clear_api_key: true` 清除密钥 |
| DELETE | `/admin/ai/catalog/providers/<id>` | 删除自定义供应商（被用户引用时拒绝） |
| POST / PUT / DELETE | `/admin/ai/catalog/models...` | 供应商下模型的新增、编辑与删除 |

非管理员调用以上写接口会被拒绝（302/401/403）。

### 测试 AI 配置

```http
POST /admin/ai/test
```

**需要认证**: 是

测试表单中选择的供应商/模型，或测试当前已保存配置。密钥留空时自动回退使用该供应商在目录中配置的密钥（或当前用户的生效密钥）。

**请求参数：**
```json
{
  "ai_provider": "deepseek",
  "ai_api_key": "",
  "ai_model": "deepseek-chat",
  "ai_base_url": ""
}
```

### AI 功能状态

```http
GET /admin/ai/status
```

**需要认证**: 是

**响应示例：**
```json
{
  "ai_enabled": true
}
```

### AI 使用历史

```http
GET /admin/ai/history
```

**需要认证**: 是

---

## 📤 文件上传API

### 上传图片

```http
POST /admin/upload
Content-Type: multipart/form-data
```

**需要认证**: 是

**请求参数：**
| 参数 | 类型 | 必需 | 说明 |
|------|------|------|------|
| file | file | 是 | 图片文件 |

**响应示例：**
```json
{
  "success": true,
  "url": "/static/uploads/images/20260316-abc123.jpg",
  "filename": "20260316-abc123.jpg",
  "original_url": "/static/uploads/images/20260316-abc123.jpg",
  "optimization_id": 1
}
```

**支持格式：** JPG, PNG, GIF, BMP, WebP, TIFF, HEIC, HEIF, MPO

### 查询图片优化状态

```http
GET /admin/image-status/{optimization_id}
```

**需要认证**: 是

**响应示例：**
```json
{
  "success": true,
  "status": "completed",
  "sizes": {
    "thumbnail": "/static/uploads/optimized/xxx_thumbnail.webp",
    "medium": "/static/uploads/optimized/xxx_medium.webp",
    "large": "/static/uploads/optimized/xxx_large.webp"
  },
  "compression_ratio": 85.5
}
```

### 移动端上传图片

```http
POST /mobile/upload
Content-Type: multipart/form-data
```

**需要认证**: 是（优先 `X-API-Key` 请求头；未带 Key 时回退 Session）

> 注意：此端点豁免全局自动 CSRF，但使用 `X-API-Key` 认证时免 CSRF；回退 Session 认证时仍需携带有效 CSRF token，且校验 Key 所属用户未被停用。

> 用法约定：返回的 `url` 是相对路径（如 `/static/uploads/images/20260316-abc123.jpg`）。
> 在 Markdown 正文中引用图片时，必须用图片语法包裹：`![说明](../<完整地址>)`，
> 不要把地址作为纯文本粘贴——纯文本中的下划线等字符会被 Markdown 解析破坏。

---

## 📝 草稿API

### 获取草稿列表

```http
GET /api/drafts?post_id={123}
```

**需要认证**: 是

**查询参数：**
| 参数 | 类型 | 说明 |
|------|------|------|
| post_id | int | 可选，筛选特定文章的草稿 |

**响应示例：**
```json
{
  "success": true,
  "drafts": [
    {
      "id": 1,
      "post_id": 123,
      "title": "草稿标题",
      "content": "草稿内容",
      "category_id": 1,
      "tags": ["tag1"],
      "updated_at": "2026-03-19T10:30:00"
    }
  ]
}
```

### 创建草稿

```http
POST /api/drafts
```

**需要认证**: 是

**请求参数：**
```json
{
  "post_id": 123,
  "title": "草稿标题",
  "content": "草稿内容",
  "category_id": 1,
  "tags": ["tag1"],
  "device_info": "iPhone 13"
}
```

### 获取单个草稿

```http
GET /api/drafts/{draft_id}
```

**需要认证**: 是

### 更新草稿

```http
PUT /api/drafts/{draft_id}
```

**需要认证**: 是

**请求参数：**
```json
{
  "title": "更新的标题",
  "content": "更新的内容",
  "category_id": 1,
  "tags": ["tag1"],
  "client_version": "2026-03-19T10:30:00",
  "server_version": "2026-03-19T10:25:00"
}
```

**冲突响应（409）：**
```json
{
  "success": false,
  "error": "检测到版本冲突",
  "status": "conflict",
  "draft": {...}
}
```

### 解决草稿冲突

```http
POST /api/drafts/resolve
```

**需要认证**: 是

**请求参数：**
```json
{
  "draft_id": 1,
  "resolution": "use_client",
  "client_content": "客户端的版本",
  "conflict_draft_id": 2,
  "current_draft_id": 1,
  "action": "merge",
  "merged_data": {...}
}
```

**resolution 选项：**
- `use_client`: 使用客户端版本
- `use_server`: 使用服务器版本
- `merge`: 合并版本

### 删除草稿

```http
DELETE /api/drafts/{draft_id}
```

**需要认证**: 是

---

## 🛠️ 工具API

### 生成分享二维码

```http
GET /api/share/qrcode?url={url}
```

**查询参数：**
| 参数 | 类型 | 说明 |
|------|------|------|
| url | string | 要生成二维码的URL（默认为首页） |

**响应示例：**
```json
{
  "qrcode": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAA..."
}
```

### 获取原图 URL

```http
GET /api/image/original-url?hash={abc123}
```

**查询参数：**
| 参数 | 类型 | 说明 |
|------|------|------|
| hash | string | 优化图片文件名中的哈希值 |

**响应示例：**
```json
{
  "success": true,
  "original_url": "/static/uploads/images/xxx.jpg",
  "exists": true,
  "filename": "xxx.jpg"
}
```

---

## 🧭 个人伴侣 API

所有接口均需登录（`@login_required`），且只读写当前登录用户自己的数据（路由实现见 `backend/routes/companion/`，功能说明见 [功能清单](../user-guide/feature-catalog.md)）。除特别注明的 CSRF 豁免端点外，写操作需带 `X-CSRFToken` 请求头。

| 分组 | 端点与要点 |
|------|------|
| 设置 | `POST /api/companion/settings`：支持**部分更新**（未传字段沿用当前值），可传 `enabled`、`include_private`、`include_unpublished`、`proactive_enabled`、`persona_prompt`、`chat_thinking_level`（`auto/off/low/high/max`；DeepSeek/GLM/火山方舟 `volces.com` 均会映射为真实思考开关与强度参数）、`chat_model`、`fast_model`、`reason_model`、`preferred_name`、`about_user`、以及 PR #66 新增的 `vision_enabled`（`auto/on/off`） |
| 自由对话（支持多话题） | `GET /api/companion/general-conversation?limit=&conversation_id=`：返回 `{success, conversation_id, messages, threads}`；`conversation_id` 不属于本人返回 404。`POST /api/companion/general-conversation`：body `{message, mode, compact, blind, conversation_id?, images?}`；`conversation_id` 非正整数 400，非本人话题 400。`images` 为图片 URL 数组（最多 6 个，PR #66） |
| 多话题管理（038） | `GET /api/companion/conversations`：活跃话题列表（含 `message_count`、`last_message`）；`POST /api/companion/conversations`：`{title?}` 创建并返回 201 `{conversation, conversations}`；`PATCH /api/companion/conversations/<id>`：`{title?}` 重命名、`{is_archived: true/false}` 归档/恢复 |
| SSE 流式对话 | `POST /api/companion/chat/stream`：`Content-Type: text/event-stream`。body `{message, mode, compact, blind, post_id?, conversation_id?, images?}`。事件见下方「SSE 事件协议」 |
| 单篇记录对话 | `GET /api/companion/conversation?post_id=<id>&limit=`；`POST /api/companion/conversation`：`{post_id, message, mode, blind, images?}` |
| 回复反馈（新行为） ⭐ | `POST /api/companion/messages/<message_id>/feedback`：body `{action, reason?}`。`action='up'`（零 LLM 存点赞示例并 helpful+1）、`action='down'`（**零 LLM 秒回、不改原文**，存 `meta.feedback_reason` 并对首次非 down 记 harmful+1）、**`action='rewrite'`**（显式触发改写并提炼经验，返回 `reply` 与 `lesson`）、`action='clear'`（清除标记）。仅支持 `role='assistant'` 且 `kind='message'` 的消息 |
| 图片上传（PR #66） | `POST /api/companion/upload-image`：`multipart/form-data` 字段 `image` 或 `file`，支持 JPG/PNG/WebP/GIF/BMP，≤15MB；返回 201 `{success, url, width, height}`，存于 `/static/uploads/companion/<uid>/` |
| Agentic 记忆 | `GET/POST /api/companion/agent-memories`、`PATCH/DELETE /api/companion/agent-memories/<id>`、`POST /api/companion/agent-memories/dream`（Dreaming 整理）、`POST /api/companion/agent-memories/logs/<log_id>/rollback`（整理批次回滚） |
| 画像 | `GET /api/companion/profile`、`POST /api/companion/profile/generate` |
| 深度理解 | `POST /api/companion/understanding/backfill`、`GET /api/companion/understanding/status`、`POST /api/companion/understanding/cancel`、`POST /api/companion/understanding/posts/<post_id>/reinclude`、`GET/POST /api/companion/assertions`、`PATCH /api/companion/assertions/<id>`、`GET /api/companion/hypotheses`、`PATCH /api/companion/hypotheses/<id>`、`POST /api/companion/exclusions` |
| 活的理解地图 | `GET /api/companion/living-context`、`GET/POST /api/companion/threads`（注意：这是长期/开放问题话题 API，不是对话会话列表）、`PATCH /api/companion/threads/<id>`、`GET/POST /api/companion/rules`、`PATCH /api/companion/rules/<id>`、`GET /api/companion/misreads`、`PATCH /api/companion/misreads/<id>`、`POST /api/companion/proactive/feedback` |
| 决策卡与月度回顾 | `GET/POST /api/companion/decisions`、`PATCH/DELETE /api/companion/decisions/<id>`、`POST /api/companion/decisions/<id>/review`、`POST /api/companion/reviews/<period>/generate`、`GET /api/companion/reviews/<period>` |

> 页面入口：`/companion`（全屏空间）与 `/admin/companion`（阅读范围、画像维护、记忆管理）。日常常用的人话设置集中在 `/agent` →「智能体设置」。

### SSE 事件协议（`/api/companion/chat/stream`）

响应格式为每个事件一行 `data: <json>`，事件间空行分隔；连接建立先发 `: connected\n\n` 注释，25 秒空闲发 `: keepalive\n\n`：

```json
{"type": "status", "text": "正在回想相关记录与记忆…"}
{"type": "status", "text": "正在搜索你的文章、随记、知识库和批注…"}
{"type": "tool_step", "name": "search_records", "text": "查到 3 条相关资料", "ok": true}
{"type": "status", "text": "正在看你提到的 1 张图片…"}
{"type": "delta", "text": "你之前写过……", "html": "<p>你之前写过……</p>"}
{"type": "replace", "text": "对齐后的完整正文", "html": "<p>对齐后的完整正文</p>"}
{"type": "done", "result": {"conversation_id": 1, "answer": "...", "reply_html": "<p>...</p>", "partial": false, "messages": [], "sources": [], "tool_actions": [], "memory_actions": []}}
```

- `delta` 已剥除 `[[sources:...]]` 标记（暂扣未闭合的 `[[` 片段，自动解开流式 JSON `reply` 包裹）；`html` 是该时刻累计正文经 `render_markdown` 清洗后的 HTML，SSE 出口会合并瞬时同批 delta 后统一渲染。
- 模型 `finish_reason='length'` 触顶时会自动带着已写正文续写（最多 2 轮）；上游断流时先从断点恢复（最多 2 次），仍失败则保留已生成部分并标记 `result.partial=true` / 消息 `meta.partial=true`（可用「接着写完」续写）。`replace` 用于流式过程与最终清洗结果不一致时整体对齐。
- 对话开始生成前先把用户消息落库；若生成彻底失败，SSE 发出 `error` 且已产生的部分回复会以 `meta.partial=true` 保存。
- `done.result.messages` 与 GET 对话接口的 assistant 消息带服务端清洗后的 `content_html`（含双视角 `meta.blind.reply_html`），前端只把该安全 HTML 写入 `innerHTML`；收到 `done` 后以 `result.messages` 重绘。
- `error` 事件形如 `{"type":"error","error":"错误信息","recoverable":true}`；前端 `companion-chat.js` 收到后不自动用非流式接口重发（避免工具重复写入或绕过并发限流），而是保留半截气泡与输入框草稿、轮询 GET 对话接口对账后台落库结果，并提供「同步结果 / 接着写完 / 重试这次问题」按钮。只有 SSE 路由明确不存在（404/405/501）才回退非流式接口。
- 前端在生成中显示「停止」按钮（中断当前读取，后台 worker 若完成则自动同步）；Nginx 需为 `/api/companion/chat/stream` 单独关闭 `proxy_buffering` 与 `gzip` 并设置 `proxy_read_timeout 600s`（部署模板已配置）。

---

## 🤖 个人智能体平台 API（`/api/agent/*`）

页面入口 `/agent`；路由实现 `backend/routes/agent.py`。除明确标注 `@api_key_required` 的接口外，均使用 `@login_required`（session 登录 + CSRF 保护）。

### 1. 总览与随记

| 方法 | 端点 | 认证 / 参数与返回 |
|---|---|---|
| GET | `/api/agent/overview` | 登录 session。返回 `{prefs, fast_model, reason_model, asr, goals, reminders, scheduled_tasks, companion:{enabled, proactive_enabled, persona_prompt, chat_model, preferred_name, about_user, vision_enabled(PR #66)}, run_summary, recent_runs, companion_enabled, migration_pending}` |
| GET | `/api/agent/journal` | `@api_key_required`（session 或 `X-API-Key`）。query：`date` 或 `start_date`/`end_date`、`limit`（≤500）、`desc`（`0/1`）。返回统一合并后的 `entries`（含 `origin: post/journal`、`entry_key`、`clean_text`、`mood`、`tags`、`url`、`has_audio` 等） |
| POST | `/api/agent/journal` | `@api_key_required`（`X-API-Key` 免 CSRF；回退 session 须校验 CSRF）。body `{content, kind, mood, energy, tags, entry_date, access_level(private 默认), source}`；写入统一私密笔记（`posts` `type='note'`），201 返回 `entry` |
| PATCH | `/api/agent/journal/<entry_id>` | 登录 session。body 可带 `origin`（`'post'`/`'journal'`，省略时若存在同名旧 journal id 则优先按 journal 更新，前端建议总是传 `origin`），以及 `content`/`clean_text`、`mood`、`tags` |
| POST | `/api/agent/transcribe` | 登录 session（CSRF 保护）。`multipart/form-data` 字段 `audio` 或 `file`（扩展名限常见音频，≤25MB），表单 `structure` 默认 `'0'`（只返回原文不调用整理模型）。**不写任何数据库表**，临时文件用完即删。返回 `{raw_text, clean_text, mood, energy, tags}` |
| POST | `/api/agent/voice` | `@api_key_required`（`X-API-Key` 免 CSRF；回退 session 须校验 CSRF）。`multipart/form-data` 音频（≤25MB）+ `kind`、`entry_date`、`structure`（默认 `'1'` 整理文字）。写入私密随记并保存音频文件到 `static/uploads/journal_audio/`，201 返回 `entry` 与 `raw_text` |
| GET | `/api/agent/note-audio/<post_id>` | 登录 session。严格校验 `posts.author_id == 当前用户` 与 metadata 中的文件名合法性后流式返回音频文件 |

### 2. 目标与提醒

| 方法 | 端点 | 参数与返回 |
|---|---|---|
| POST | `/api/agent/goals` | `{title, horizon('year/quarter/month'), metric, target_value, end_at}` 创建正式 `active` 目标，201 返回 `goal` |
| PATCH | `/api/agent/goals/<goal_id>` | `{status, title, target_value, current_value, note / progress_note}` 更新；只能改本人目标，返回 `goal` |
| POST | `/api/agent/goals/<goal_id>/confirm` | `{approve: true/false}`（默认 `true`）确认目标提案：`approve=true` 改 `active` 并记一条确认备注，否则改 `dropped` |
| POST | `/api/agent/reminders` | `{content, remind_at('YYYY-MM-DD HH:MM' 本地时间), repeat_type('none/daily/weekly', 默认 none), repeat_weekdays?([0-6])}`；201/200 返回 `reminder`（含 `repeat_label`、`remind_local`） |
| PATCH | `/api/agent/reminders/<reminder_id>` | `{status}` 支持 `pending` / `done` / `cancelled`（仅能修改 `pending/sending` 状态的本人的提醒） |

### 3. 自定义周期任务（038）

| 方法 | 端点 | 说明 |
|---|---|---|
| GET | `/api/agent/tasks` | 返回本人全部周期任务列表 `{tasks: [...]}`（含 `weekdays` 数组、`repeat_label`） |
| POST | `/api/agent/tasks` | `{title?, prompt, repeat_type('daily/weekly'), time_of_day('HH:MM'), weekdays?, push_enabled?, enabled?}`；`weekly` 未传 `weekdays` 默认今天星期；201 返回 `task` |
| PATCH | `/api/agent/tasks/<task_id>` | 更新任意子集字段（校验 `HH:MM` 与 `repeat_type`），返回最新 `task`；非本人或不存在 404 |
| DELETE | `/api/agent/tasks/<task_id>` | 删除本人周期任务 |
| POST | `/api/agent/tasks/<task_id>/run` | 立即同步试运行一次（`manual=True`、`push_override=False`：不强发推送，但结果写对话流并记 `agent_runs`）。返回 `{result: {content, silent, message_id, ...}}` |

### 4. 偏好、简报、审计与一次性确认令牌

| 方法 | 端点 | 说明 |
|---|---|---|
| POST | `/api/agent/preferences` | 更新 `fast_model` / `reason_model`（同步写入 `companion_settings`）或简报与推送偏好（`morning_briefing_enabled/time`、`evening_review_enabled/time`、`weekly_audit_enabled`、`notify_provider(''/'webhook'/'serverchan'/'telegram')`、`notify_webhook_url`、`notify_telegram_chat_id`） |
| POST | `/api/agent/push-test` | 发一条测试推送到当前配置渠道，返回 `{sent, push:{...}}`（`sent` 为 HTTP/渠道实际成败） |
| POST | `/api/agent/briefings/run` | `{kind: 'morning'/'evening'/'weekly', push: false 默认}` 同步生成简报/周审计，返回 `{result: {content, title, message_id, sources, push}}`；`weekly` 同时创建知识库文档并在 `sources` 给链接 |
| GET | `/api/agent/runs` | 返回最近 40 条 `agent_runs` 审计与近 7 天汇总 `{runs, summary}` |
| POST | `/api/agent/confirmations/<token>/execute` | **敏感操作二次确认执行**（登录 session + CSRF）。原子消费一次性令牌（`consume_agent_confirmation`），仅支持 `action='publish_post'` 且文章属于本人。成功返回 `{post_id, title, post_url, already_published, message}`，并将 `is_published` 置 1、`access_level` 置 `'public'`；令牌过期/已用/他人尝试返回 400 |

### 5. 编辑器统一 Agent 副驾驶（PR #66）

- **`POST /api/agent/copilot`**（`@login_required` + CSRF）
- 请求体 JSON：

```json
{
  "surface": "blog_quill",
  "preset": "chat",
  "prompt": "帮我参考以前写过的笔记补一段",
  "title": "草稿标题",
  "content": "<p>草稿正文</p>",
  "content_format": "html",
  "selection_text": "",
  "category_id": null,
  "tags": ["效率"],
  "categories": [{"id": 1, "name": "随笔"}],
  "post_id": 12,
  "history": [{"role": "user", "content": "上一条问题"}, {"role": "assistant", "content": "上一次回答"}]
}
```

- `surface` 支持 `blog_quill`（HTML）与 `knowledge_blocknote`（Markdown）；`preset` 支持 `chat`、`organize`、`title`、`tags`、`summary`、`continue`、`restructure`、`polish`、`recommend`、`outline`。
- 响应 `{success: true, reply, result_text, result_html, edit_mode, edit_proposal, suggestion, tags, suggested_title, recommendations, tool_trace, usage, model, vision_used, latency_ms}`。
- **接口本身绝不修改 `posts` 正文或发布文章**：模型通过 `propose_draft_edit` / `propose_draft_metadata` 只把提案写入响应 JSON，由前端编辑器预览后由用户点击应用。
- 错误码：参数错误 `400`；未启用/未配置模型 `400`（返回 `ai_not_configured: true`）；模型执行异常 `502`（写 `agent_runs` `status='error'` 审计）。

---

## ⚠️ 错误响应

所有API在错误情况下返回统一格式：

```json
{
  "success": false,
  "error": "错误消息描述"
}
```

### 常见错误码

| HTTP状态码 | 说明 |
|-----------|------|
| 200 | 请求成功 |
| 400 | 请求参数错误 |
| 401 | 未认证 |
| 403 | 权限不足 |
| 404 | 资源不存在 |
| 409 | 资源冲突（如草稿冲突） |
| 413 | 请求体过大 |
| 429 | 请求过于频繁（速率限制） |
| 500 | 服务器内部错误 |

---

## 🔒 权限说明

### 用户角色

| 角色 | 权限 |
|------|------|
| **admin** | 所有权限，包括用户管理 |
| **editor** | 创建、编辑文章，管理评论 |
| **author** | 只能管理自己的文章 |

### 访问控制

文章访问级别：
- `public`: 公开可见
- `login`: 登录用户可见
- `password`: 需要密码访问
- `private`: 仅作者可见

---

## 📊 速率限制

| 端点类型 | 限制 |
|----------|------|
| AI功能 | 10次/分钟（可配置） |
| 其他API | 1000次/天, 200次/小时 |

---

## 🔐 CSRF 豁免端点

CSRF 豁免列表在 `backend/bootstrap/security.py` 的 `CSRF_EXEMPT_ENDPOINTS` 中显式维护（按端点名单独豁免，绝不整蓝图豁免）。当前豁免全局自动 CSRF 的端点如下（其中所有 `@api_key_required` 端点在回退 session 认证时仍会由装饰器手动校验 CSRF）：

- `/knowledge_base/api/plugin/submit`、`/knowledge_base/api/plugin/validate` — 浏览器扩展采集与校验（`X-API-Key` 免 CSRF，回退 session 须 CSRF）
- `/api/plugin/submit`、`/api/plugin/validate` — 旧版兼容路径插件接口（同上）
- `/mobile/upload` — 移动端图片上传（同上）
- `/admin/backup/restore` — 备份恢复（因为 ZIP 超过全局 body 上限需要先跳过全局拦截，**视图内部自己手动校验 CSRF**，并非无 CSRF 保护）
- `/api/agent/journal`（POST 创建随记）与 `/api/agent/voice`（POST 语音上传）— 使用 `@api_key_required`（`X-API-Key` 免 CSRF，回退 session 须 CSRF）

`/admin/ai/test` 已移出豁免列表，按普通后台接口要求 CSRF token；且只有显式传入新 `ai_api_key` 时才允许搭配本次请求的 `ai_base_url` 测试。

其余 `/api/agent/*`、`/api/companion/*` 的写接口**均需要 `X-CSRFToken`**。

---

## 📚 相关文档

- [系统架构文档](overview.md)
- [部署指南](../admin/deployment.md)
- [快速启动](../admin/quick-upgrade.md)
- [文档索引](../README.md)

---

**更新日志：**
- v2.5 (2026-12-25): 新增个人伴侣 API 分组，补齐 018～025 迁移引入的对话、Agentic 记忆、画像、深度理解、决策卡与月度回顾端点
- v2.6 (2026-12-26): AI 配置升级为多供应商保存与切换（该交互随后于 v2.7 调整）
- v2.7 (2026-12-26): API 密钥统一收敛到「AI 供应商」新增/编辑供应商弹窗（`ai_providers.api_key`），移除用户侧 `/admin/ai/providers*` 接口与 `user_ai_providers` 表，AI 设置页精简为选择供应商与模型
- v2.4 (2026-09-25): 新增统一搜索/语义搜索/相关推荐端点，新增回顾API（那年今日/热力图/每周回顾）；配套功能见 [个人效率功能说明](../user-guide/search-and-review.md)
- v2.2 (2026-03-19): 更新所有 API 端点，补充 Passkey、知识库、AI 功能、移动端等遗漏端点
- v2.2 (2026-03-16): 初始版本
