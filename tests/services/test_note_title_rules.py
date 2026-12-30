"""日常随记标题规则纯单测（服务端 build_quick_note_title）。"""
import pytest

from backend.services.note_title import build_quick_note_title, normalize_note_plain_text


@pytest.mark.unit
class TestQuickNoteTitleParagraphRule:
    """快速记事弹窗规则（PC 与移动端统一，保留原 buildTitleFromContent 格式）。"""

    def test_manual_title_wins_and_locks(self):
        title, locked = build_quick_note_title('  我的手填标题  ', '完全不同的正文内容超过六个字', local_date='2026-12-30')
        assert title == '我的手填标题'
        assert locked is True

    def test_long_first_line_truncated_to_24(self):
        content = '今天把项目的目录结构和权限设计全部整理完了并且顺便改了几个样式问题'
        title, locked = build_quick_note_title('', content, local_date='2026-12-30')
        assert title == content[:24]
        assert locked is False

    def test_html_and_entities_cleaned(self):
        content = '<p>第一条&nbsp;灵感&nbsp;&amp;&nbsp;想法&#39;s 记录，</p><p>第二行</p>'
        normalized = normalize_note_plain_text(content)
        assert normalized == "第一条 灵感 & 想法's 记录， 第二行"
        # 去掉末尾逗号后 >=6 字直接作为标题
        title, _ = build_quick_note_title('', content, local_date='2026-12-30')
        assert title == "第一条 灵感 & 想法's 记录， 第二行"

    def test_trailing_punctuation_stripped(self):
        title, _ = build_quick_note_title('', '<p>今天把方案彻底定下来了！！！</p>', local_date='2026-12-30')
        assert title == '今天把方案彻底定下来了'

    def test_short_candidate_appends_date_exact_format(self):
        # 2 个字（1~5 字）保留历史格式 "<候选>· YYYY-MM-DD"
        title, _ = build_quick_note_title('', '<p>收工。</p>', local_date='2026-12-30')
        assert title == '收工· 2026-12-30'

        title2, _ = build_quick_note_title('', '<p>好点子，</p>', local_date='2026-12-30')
        assert title2 == '好点子· 2026-12-30'

    def test_exactly_five_and_six_chars_boundary(self):
        t5, _ = build_quick_note_title('', '五个字整呢', local_date='2026-01-02')
        assert t5 == '五个字整呢· 2026-01-02'
        t6, _ = build_quick_note_title('', '六个字整整呢', local_date='2026-01-02')
        assert t6 == '六个字整整呢'

    def test_image_only_fallbacks(self):
        t_img, _ = build_quick_note_title('', '<p><img src="/a.webp"></p>', image_count=1, local_date='2026-12-30')
        assert t_img == '图片随记 · 2026-12-30'

        t_empty, _ = build_quick_note_title('', '   ', image_count=0, local_date='2026-12-30')
        assert t_empty == '移动随记· 2026-12-30'

    def test_local_date_passed_from_client_preferred(self):
        # 跨零点时以客户端本地日期为准
        title, _ = build_quick_note_title('', '短', local_date='2026-01-01')
        assert title == '短· 2026-01-01'


@pytest.mark.unit
class TestSentenceRuleForNonModalChannels:
    """语音 / 外部 API / 伴侣工具的首句规则。"""

    def test_sentence_cut_by_period_not_paragraph_trailing(self):
        title, locked = build_quick_note_title('', '今天陪爸妈吃饭。下午又去逛了公园。', title_rule='sentence')
        assert title == '今天陪爸妈吃饭'
        assert locked is False

    def test_sentence_fallback(self):
        title, _ = build_quick_note_title('', '', title_rule='sentence')
        assert title == '语音随记'
