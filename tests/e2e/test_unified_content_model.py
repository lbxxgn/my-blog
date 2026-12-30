"""统一内容模型 Chrome E2E：随记默认私密与标题规则、存草稿落库与草稿箱找回、扩展同 URL 合并入知识库目录。"""

import uuid
from urllib.parse import quote

import pytest
import requests

from .harness import login

pytestmark = pytest.mark.e2e


def test_quick_note_modal_defaults_private_and_title_rule(page, seed):
    login(page, seed['admin_username'], seed['admin_password'])

    # 即使本地残留上次选过公开的偏好，重新打开弹窗仍默认 private
    page.eval("localStorage.setItem('mobile_editor_access_pref', 'public'); true")
    page.goto('/')
    page.eval('window.openMobileEditor(); true')
    page.wait_for("document.getElementById('mobileEditorPanel').classList.contains('show')")

    state = page.eval(
        "({title: document.getElementById('mobileEditorTitleText').textContent, "
        "btn: document.getElementById('mobileEditorPublish').innerText, "
        "privActive: document.querySelector('#mobileEditorAccessSeg [data-access-mode=\"private\"]').classList.contains('active')})"
    )
    assert state['title'] == '日常随记'
    assert '私密' in state['btn'] and state['privActive'] is True

    # 输入一段 6 字以上的内容并记下 -> 标题为首段截断、access_level=private
    marker = f'记事规则{uuid.uuid4().hex[:6]}'
    text = f'{marker}今天把统一内容模型梳理清楚了。第二句不应进标题。'
    page.set_value('#mobileEditorTextarea', text)
    page.wait_for('!document.getElementById("mobileEditorPublish").disabled')
    page.click('#mobileEditorPublish')
    page.wait_for("!document.getElementById('mobileEditorPanel').classList.contains('show')", timeout=20)

    found = page.wait_for_async(
        f"""(async function() {{
            const res = await fetch('/api/agent/journal?limit=50', {{credentials: 'same-origin'}});
            const data = await res.json();
            const hit = (data.entries || []).find(e => (e.clean_text || '').indexOf({marker!r}) !== -1);
            return hit ? {{title: hit.title, access: hit.access_level, published: hit.is_published, kind: hit.content_kind}} : null;
        }})()"""
    )
    assert found['access'] == 'private'
    assert found['published'] is True and found['kind'] == 'note'
    assert found['title'] == text.split('。')[0][:24]


def test_save_draft_lands_in_db_and_agent_draftbox_recovers_it(page, seed):
    login(page, seed['admin_username'], seed['admin_password'])
    page.goto('/agent')
    marker = f'草稿暗号{uuid.uuid4().hex[:6]}'

    page.eval('window.openMobileEditor(); true')
    page.wait_for("document.getElementById('mobileEditorPanel').classList.contains('show')")
    page.set_value('#mobileEditorTextarea', f'{marker}写到一半还没想好结尾的随记')
    page.click('#mobileEditorSaveDraft')
    page.wait_for("!document.getElementById('mobileEditorPanel').classList.contains('show')", timeout=20)

    # 服务端 posts 草稿箱接口能查到该草稿（不是 localStorage 假草稿）
    drafts = page.wait_for_async(
        f"""(async function() {{
            const res = await fetch('/api/agent/journal?status=draft&limit=50', {{credentials: 'same-origin'}});
            const data = await res.json();
            const hit = (data.entries || []).find(e => (e.clean_text || '').indexOf({marker!r}) !== -1);
            return hit ? {{id: hit.id, published: hit.is_published, status: hit.status}} : null;
        }})()"""
    )
    assert drafts is not None and drafts['published'] is False and drafts['status'] == 'draft'

    # 模拟换会话：清掉本地缓存后重载 /agent，切到「草稿箱」仍能看到这条草稿
    page.eval('localStorage.clear(); true')
    page.goto('/agent')
    page.wait_for("document.getElementById('open-quick-note-btn') !== null")
    page.click('[data-note-status="draft"]')
    page.wait_for(f"document.getElementById('journal-list').innerText.includes('{marker}')")

    # 草稿不出现在默认「已记下」时间线里
    page.click('[data-note-status="published"]')
    page.wait_for("document.querySelector('[data-note-status=\"published\"]').getAttribute('aria-pressed') === 'true'")


def test_extension_multiple_selections_merge_into_kb_default_category(page, seed, e2e_server):
    base = e2e_server['base_url']
    headers = {'X-API-Key': seed['api_key']}
    token = uuid.uuid4().hex[:8]
    url = f'https://example.com/deep-article/{token}'

    r1 = requests.post(f'{base}/knowledge_base/api/plugin/submit', headers=headers, json={
        'title': f'E2E 外部资料合集 {token}', 'content': f'第一段精华摘录 {token}',
        'source_url': url + '#top', 'tags': ['精读'], 'remark': '第一段备注',
    }, timeout=10)
    assert r1.status_code == 200 and r1.json()['created'] is True
    doc_id = r1.json()['doc_id']

    r2 = requests.post(f'{base}/api/plugin/submit', headers=headers, json={
        'title': f'E2E 外部资料合集 {token}', 'content': f'第二段精华摘录 {token}',
        'source_url': url + '#middle', 'tags': ['方法论'],
    }, timeout=10)
    assert r2.status_code == 200 and r2.json()['merged'] is True and r2.json()['doc_id'] == doc_id

    # 打开知识库首页能看到默认分类「资料卡片（外部收藏素材）」，目录页能看到该资料文档
    login(page, seed['admin_username'], seed['admin_password'])
    page.goto('/knowledge/')
    page.wait_for("document.body.innerText.includes('资料卡片（外部收藏素材）')")

    page.goto(f'/knowledge/category/{r1.json()["category_id"]}')
    page.wait_for(f"document.body.innerText.includes('E2E 外部资料合集 {token}')")

    page.goto(f'/knowledge/doc/{doc_id}')
    page.wait_for(f"document.body.innerText.includes('第一段精华摘录 {token}') && document.body.innerText.includes('第二段精华摘录 {token}')")
    has_source_link = page.eval(
        f"!!document.querySelector('a.kb-source-link[href=\"{url}\"]')"
    )
    assert has_source_link is True

    # 全站搜索不再出现卡片分组
    page.goto('/search?q=' + quote('外部资料合集') + '&source=all')
    page.wait_for('document.querySelector(".posts-list, .empty-state") !== null')
    assert page.eval("!document.querySelector('.note-badge-card') && !document.querySelector('.note-badge-annotation')") is True
