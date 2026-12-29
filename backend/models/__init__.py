"""Models Package

数据库模型与函数的统一门面。领域实现位于本包内的独立模块：

- db.py            连接 / 上下文 / 建表初始化 / FTS 索引
- users.py         用户、Passkey、AI 配置与历史、API Key
- posts.py         文章 CRUD / 搜索 / 访问控制
- categories.py    博客分类
- knowledge.py     知识库分类树与文档
- tags.py          标签
- comments.py      评论与图片优化记录
- cards.py         卡片与标注
- draft.py         多设备草稿同步与冲突恢复
- companion/       伴侣设置、画像、对话、决策卡、月度回顾与相处规则（含 living.py）
- companion_understanding/ 证据观察、反证假设、用户断言、来源排除与回填状态
- companion_memory/ 伴侣 Agentic 跨会话记忆、混合召回、审计日志与气泡反馈
- revisions.py     文章修订历史
- site_settings.py 站点键值配置
- ai_catalog.py    AI 提供商与模型目录
- utils.py         HTML 清理与文本截断

公开 API 由各领域模块的 ``__all__`` 声明，包层只做聚合。``draft.py`` 直接依赖 ``.db``
连接上下文，无循环导入，已纳入统一聚合。唯一例外是 ``embeddings.py``：它会拉起 numpy，
请按 ``from backend.models.embeddings import ...`` 显式导入，避免默认门面加载成本。
"""

from . import (
    db,
    utils,
    tags,
    categories,
    users,
    cards,
    posts,
    comments,
    companion,
    companion_understanding,
    companion_memory,
    knowledge,
    revisions,
    site_settings,
    ai_catalog,
    draft,
)
from .companion import living as companion_living

# 聚合顺序即文档顺序；同一名称不应出现在两个模块的 __all__ 中
_MODULES = (
    db,
    utils,
    tags,
    categories,
    users,
    cards,
    posts,
    comments,
    companion,
    companion_understanding,
    companion_living,
    companion_memory,
    knowledge,
    revisions,
    site_settings,
    ai_catalog,
    draft,
)
for _module in _MODULES:
    for _name in _module.__all__:
        globals()[_name] = getattr(_module, _name)

__all__ = sorted({_name for _module in _MODULES for _name in _module.__all__})

del _module
