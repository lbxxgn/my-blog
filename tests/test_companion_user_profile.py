"""伴侣“关于我”资料卡：称呼/资料保存、固定注入、自动识别与后台改版。"""
import sqlite3

import pytest

from backend.services.companion.llm.understanding.prompts import _COMPANION_STYLE_GUIDE
from backend.models import get_companion_settings, update_companion_settings
from backend.services.companion.conversation import chat_general
from backend.services.companion.user_profile import build_about_user_context
from backend.services.companion.user_profile import detect_preferred_name
from backend.services.companion.user_profile import save_preferred_name_from_message


class _CaptureProvider:
    def __init__(self, reply='知道啊，乐乐。怎么突然考我？'):
        self.calls = []
        self.reply = reply

    def chat_messages(self, messages, temperature=0.95, max_tokens=900, thinking_level='default', **kwargs):
        self.calls.append({
            'messages': [dict(m) for m in messages],
            'temperature': temperature,
            'max_tokens': max_tokens,
            'thinking_level': thinking_level,
        })
        return {
            'text': self.reply,
            'tokens_used': 20, 'input_tokens': 10, 'output_tokens': 10,
            'model': 'fake', 'cost': 0, 'currency': 'CNY',
        }


def _enable(user_id, **kwargs):
    values = {'enabled': True}
    values.update(kwargs)
    return update_companion_settings(user_id, **values)


def test_migration_026_idempotent_and_preserves_existing_settings(tmp_path, monkeypatch):
    import backend.config as config
    from backend.migrations.migrate_companion_user_profile import migrate

    db_path = tmp_path / 'm026.db'
    conn = sqlite3.connect(db_path)
    conn.execute('CREATE TABLE companion_settings (user_id INTEGER PRIMARY KEY, enabled INTEGER DEFAULT 0)')
    conn.execute('INSERT INTO companion_settings VALUES (1, 1)')
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_path}')

    assert migrate() is True
    assert migrate() is True

    conn = sqlite3.connect(db_path)
    columns = {row[1] for row in conn.execute('PRAGMA table_info(companion_settings)').fetchall()}
    row = conn.execute(
        'SELECT enabled, preferred_name, about_user FROM companion_settings WHERE user_id = 1'
    ).fetchone()
    conn.close()
    assert {'preferred_name', 'about_user'} <= columns
    assert row == (1, '', '')


def test_about_user_fields_validation_and_api(client, test_user):
    user_id = test_user['id']
    saved = update_companion_settings(
        user_id, enabled=True, preferred_name='  乐乐  ',
        about_user='  我在深圳做软件，最近在写 my-blog。\n不喜欢被说教。  ')
    assert saved['preferred_name'] == '乐乐'
    assert saved['about_user'].startswith('我在深圳做软件')
    assert get_companion_settings(user_id)['preferred_name'] == '乐乐'

    with pytest.raises(ValueError):
        update_companion_settings(user_id, enabled=True, preferred_name='乐' * 31)
    with pytest.raises(ValueError):
        update_companion_settings(user_id, enabled=True, preferred_name='乐\n乐')
    with pytest.raises(ValueError):
        update_companion_settings(user_id, enabled=True, about_user='我' * 1501)

    client.post('/login', data={'username': test_user['username'], 'password': test_user['password']})
    bad = client.post('/api/companion/settings', json={'about_user': 123})
    assert bad.status_code == 400
    ok = client.post('/api/companion/settings', json={
        'preferred_name': '乐乐',
        'about_user': '城市：深圳\n职业：软件工程\n希望被直接回应，不喜欢空洞安慰。',
    })
    assert ok.status_code == 200
    body = ok.get_json()['settings']
    assert body['preferred_name'] == '乐乐'
    assert '深圳' in body['about_user']


@pytest.mark.parametrize('text, expected', [
    ('以后叫我乐乐', '乐乐'),
    ('以后叫我乐乐吧', '乐乐'),
    ('叫我阿迟就行', '阿迟'),
    ('你可以叫我小满。', '小满'),
    ('我叫乐乐，你呢', '乐乐'),
    ('我的名字叫乐乐', '乐乐'),
    ('记住：以后叫我乐乐', '乐乐'),
    ('你现在知道怎么叫我吗？', None),
    ('别叫我乐乐', None),
    ('不要再叫我这个称呼', None),
    ('叫我一声', None),
    ('我叫了外卖', None),
    ('我叫你一声', None),
    ('我叫外卖了', None),
])
def test_detect_preferred_name(text, expected):
    assert detect_preferred_name(text) == expected


def test_about_user_fixed_in_system_prompt_and_direct_name_answer(test_user):
    user_id = test_user['id']
    _enable(
        user_id,
        preferred_name='乐乐',
        about_user='我在深圳做软件，最近在写 my-blog。\n不喜欢被说教，也不喜欢空洞安慰。',
    )
    provider = _CaptureProvider()
    result = chat_general(user_id, '你现在知道怎么叫我吗？', mode='chat', provider=provider)

    assert result['answer'] == '知道啊，乐乐。怎么突然考我？'
    messages = provider.calls[-1]['messages']
    system = messages[0]['content']
    assert '你一直叫对方“乐乐”' in system
    assert '我在深圳做软件' in system
    assert '不喜欢被说教' in system
    assert '不要再反问确认' in system
    assert '<context_for_this_turn>' not in system
    assert '我记着但得确认一下' in system  # 明确禁掉这种打太极句式
    # 精简后的提示词更偏正向引导，不再堆大量“不要每句……”禁令
    assert '可以亲近、可以开玩笑' in _COMPANION_STYLE_GUIDE
    assert '不要每句都先复述' not in _COMPANION_STYLE_GUIDE


def test_preferred_name_auto_saved_before_this_turn_generation(test_user):
    user_id = test_user['id']
    _enable(user_id)
    provider = _CaptureProvider(reply='好，乐乐。以后就这么叫你。')

    chat_general(user_id, '以后叫我乐乐吧', mode='chat', provider=provider)

    assert get_companion_settings(user_id)['preferred_name'] == '乐乐'
    system = provider.calls[-1]['messages'][0]['content']
    assert '你一直叫对方“乐乐”' in system


def test_negative_name_statements_do_not_overwrite_preferred_name(test_user):
    user_id = test_user['id']
    _enable(user_id, preferred_name='乐乐')
    assert save_preferred_name_from_message(user_id, '别叫我乐乐') is None
    assert save_preferred_name_from_message(user_id, '你现在知道怎么叫我吗？') is None
    assert get_companion_settings(user_id)['preferred_name'] == '乐乐'


def test_empty_about_user_uses_safe_fallback():
    block = build_about_user_context(settings={'preferred_name': '', 'about_user': ''})
    assert '直接用“你”' in block
    assert '不用猜' in block


def test_admin_page_groups_sections_into_tabs_and_exposes_profile_fields(client, test_user):
    client.post('/login', data={'username': test_user['username'], 'password': test_user['password']})
    html = client.get('/admin/companion').get_data(as_text=True)

    assert '资料与设置' in html
    assert '阅读范围' in html
    assert '画像与记忆' in html
    assert '高级维护' in html
    assert '我是谁' in html
    assert '他是谁' in html
    assert 'data-admin-tab="profile"' in html
    assert 'data-admin-tab="reading"' in html
    assert 'data-admin-tab="memory"' in html
    assert 'data-admin-tab="advanced"' in html
    assert html.count('data-admin-tab-panel=') == 4
    # 阅读范围独立成 tab，不再和“我是谁/他是谁”挤在同一个面板里
    profile_panel = html.split('data-admin-tab-panel="profile"', 1)[1].split('data-admin-tab-panel="reading"', 1)[0]
    reading_panel = html.split('data-admin-tab-panel="reading"', 1)[1].split('data-admin-tab-panel="memory"', 1)[0]
    assert 'name="preferred_name"' in profile_panel
    assert 'name="about_user"' in profile_panel
    assert 'name="persona_prompt"' in profile_panel
    assert 'name="include_private"' not in profile_panel
    assert 'name="include_private"' in reading_panel
    assert '不参与长期理解的分类' in reading_panel
    assert 'name="proactive_enabled"' in reading_panel
    assert 'name="preferred_name"' not in reading_panel
    assert 'id="agent-memories-section"' in html
    assert 'id="companion-rules-section"' in html
    assert 'id="companion-misreads-section"' in html
    assert '干扰过滤与来源排除' in html
    assert '它记住的正式事实与纠正' in html
    # 完整画像不再逐段展示“这段的依据”；旧版候选线索、旧变化事件、重复入口都已删除
    assert '这段的依据' not in html
    assert '旧版候选线索' not in html
    assert '理解变化记录' not in html
    assert 'id="agent-memory-form"' not in html
    assert 'id="companion-assertion-form"' not in html
    assert '在“我是谁”或记忆里写就够了' not in html



def test_migration_027_profile_source_counts_idempotent(tmp_path, monkeypatch):
    import backend.config as config
    from backend.migrations.migrate_companion_profile_sources import migrate

    db_path = tmp_path / 'm027.db'
    conn = sqlite3.connect(db_path)
    conn.execute('CREATE TABLE companion_profile (user_id INTEGER PRIMARY KEY)')
    conn.execute('INSERT INTO companion_profile VALUES (1)')
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_path}')

    assert migrate() is True
    assert migrate() is True

    conn = sqlite3.connect(db_path)
    columns = {row[1] for row in conn.execute('PRAGMA table_info(companion_profile)').fetchall()}
    row = conn.execute(
        'SELECT memory_count, profile_card_count FROM companion_profile WHERE user_id = 1'
    ).fetchone()
    conn.close()
    assert {'memory_count', 'profile_card_count'} <= columns
    assert row == (0, 0)
