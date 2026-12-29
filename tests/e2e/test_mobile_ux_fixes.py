"""端到端：移动端伴侣适配、我的文章分页、详情页按钮宽度与知识库编辑器面板布局。"""

import sqlite3
import time
from contextlib import contextmanager

import pytest

from .harness import login

pytestmark = pytest.mark.e2e


@contextmanager
def mobile_viewport(page, width=390, height=844):
    page.cdp.send(
        'Emulation.setDeviceMetricsOverride',
        {'width': width, 'height': height, 'deviceScaleFactor': 2, 'mobile': True},
    )
    try:
        yield
    finally:
        page.cdp.send('Emulation.clearDeviceMetricsOverride')


def _set_companion(page, enabled):
    result = page.fetch_json('/api/companion/settings', method='POST', payload={'enabled': enabled})
    assert result['status'] == 200, result


def _seed_posts(db_path, author_id, count, marker):
    ids = []
    conn = sqlite3.connect(db_path)
    try:
        for i in range(count):
            cur = conn.execute(
                "INSERT INTO posts (title, content, is_published, author_id, post_type, type, access_level, content_format) "
                "VALUES (?, ?, 1, ?, 'blog', 'post', 'public', 'html')",
                (f'{marker} 第{i + 1}篇', f'<p>{marker} 第{i + 1}篇正文</p>', author_id),
            )
            ids.append(cur.lastrowid)
        conn.commit()
    finally:
        conn.close()
    return ids


def _delete_posts(db_path, ids):
    if not ids:
        return
    conn = sqlite3.connect(db_path)
    try:
        placeholders = ','.join('?' for _ in ids)
        conn.execute(f"DELETE FROM posts WHERE id IN ({placeholders})", ids)
        conn.commit()
    finally:
        conn.close()


def test_mobile_companion_layout_and_entry(page, seed):
    login(page, seed['admin_username'], seed['admin_password'])
    _set_companion(page, True)
    try:
        _run_mobile_companion_checks(page)
    finally:
        page.cdp.send('Emulation.clearDeviceMetricsOverride')
        _set_companion(page, False)


def _run_mobile_companion_checks(page):
    with mobile_viewport(page):
        page.goto('/companion')
        page.wait_for("!!document.querySelector('[data-chat-input]')")
        page.wait_for("!!document.querySelector('[data-chat-rail-toggle]')")
        time.sleep(0.6)

        layout = page.eval("""(() => {
            const r = (s) => { const e = document.querySelector(s); const b = e.getBoundingClientRect(); return {top: b.top, bottom: b.bottom, h: b.height, w: b.width}; };
            return {
                vh: window.innerHeight,
                threadBar: r('.companion-thread-bar'),
                messages: r('[data-chat-messages]'),
                form: r('.companion-chat-form'),
                sendW: document.querySelector('[data-chat-send]').getBoundingClientRect().width,
                blindW: document.querySelector('.companion-blind-toggle').getBoundingClientRect().width,
            };
        })()""")
        assert layout['threadBar']['h'] <= 44, layout
        assert layout['messages']['h'] >= 350, layout
        assert layout['form']['bottom'] <= layout['vh'] + 1, layout
        assert layout['sendW'] < 200 and layout['blindW'] < 200, layout

        page.click('[data-chat-rail-toggle]')
        page.wait_for("getComputedStyle(document.querySelector('.companion-living-rail')).display === 'flex'")
        rail_top = page.eval("document.querySelector('.companion-living-rail').getBoundingClientRect().top")
        thread_bottom = page.eval("document.querySelector('.companion-thread-bar').getBoundingClientRect().bottom")
        assert rail_top >= thread_bottom - 2
        page.click('[data-chat-rail-toggle]')
        page.wait_for("getComputedStyle(document.querySelector('.companion-living-rail')).display === 'none'")

        page.click('[data-chat-thread-more-btn]')
        page.wait_for("getComputedStyle(document.querySelector('.companion-thread-more-menu')).display === 'flex'")
        page.click('[data-chat-messages]')
        page.wait_for("getComputedStyle(document.querySelector('.companion-thread-more-menu')).display === 'none'")

        page.goto('/')
        page.wait_for("!!document.querySelector('.nav-item[data-page=\"profile\"]')")
        page.click('.nav-item[data-page="profile"]')
        page.wait_for("!!document.querySelector('.profile-links a[href=\"/companion\"]')")
        page.click('.profile-links a[href="/companion"]')
        page.wait_path('/companion')


def test_mobile_post_companion_buttons_compact(page, seed, e2e_server):
    login(page, seed['admin_username'], seed['admin_password'])
    _set_companion(page, True)
    db_path = e2e_server['tmpdir'] / 'e2e.db'
    ids = _seed_posts(db_path, seed['admin_id'], 1, '按钮宽度巡检专属文章')
    try:
        with mobile_viewport(page):
            page.goto(f'/post/{ids[0]}')
            page.wait_for("!!document.getElementById('companion-exclusion-toggle')")
            widths = page.eval("""(() => {
                return ['companion-exclusion-toggle', 'companion-post-toggle'].map(id => {
                    const el = document.getElementById(id);
                    return el ? Math.round(el.getBoundingClientRect().width) : null;
                }).filter(w => w !== null);
            })()""")
            assert widths, 'companion buttons should render on post detail'
            assert all(w < 180 for w in widths), widths
    finally:
        page.cdp.send('Emulation.clearDeviceMetricsOverride')
        _delete_posts(db_path, ids)
        _set_companion(page, False)


def test_mobile_my_posts_load_more(page, seed, e2e_server):
    login(page, seed['admin_username'], seed['admin_password'])
    db_path = e2e_server['tmpdir'] / 'e2e.db'
    ids = _seed_posts(db_path, seed['admin_id'], 25, '移动端分页加载文章')
    try:
        first = page.fetch_json('/mobile/my-posts?tab=published&page=1&per_page=10')
        second = page.fetch_json('/mobile/my-posts?tab=published&page=2&per_page=10')
        assert first['status'] == 200 and second['status'] == 200
        assert first['data']['has_more'] is True
        ids1 = {p['id'] for p in first['data']['posts']}
        ids2 = {p['id'] for p in second['data']['posts']}
        assert not (ids1 & ids2)

        with mobile_viewport(page):
            page.goto('/')
            page.wait_for("!!document.querySelector('.nav-item[data-page=\"my-posts\"]')")
            page.click('.nav-item[data-page="my-posts"]')
            page.wait_for("document.querySelectorAll('#my-posts-list article.post-card').length === 10")
            page.wait_for("!!document.querySelector('.my-posts-more-btn')")
            page.click('.my-posts-more-btn')
            page.wait_for("document.querySelectorAll('#my-posts-list article.post-card').length >= 20")
    finally:
        page.cdp.send('Emulation.clearDeviceMetricsOverride')
        _delete_posts(db_path, ids)


def test_kb_editor_sidebar_fixed_width_and_bottom_ai(page, seed, frontend_built):
    if not frontend_built:
        pytest.skip('前端产物未构建，跳过知识库 React 编辑器 E2E')
    login(page, seed['admin_username'], seed['admin_password'])

    page.goto('/knowledge/doc/new')
    page.wait_for("!!document.querySelector('.kb-ai-bottom-panel .kb-ai-panel')", timeout=20)
    tabs = page.eval("Array.from(document.querySelectorAll('.kb-panel-tabs button')).map(b => b.textContent.trim())")
    assert tabs == ['大纲', '信息', '相关']

    widths = []
    for label in ['大纲', '信息', '相关', '大纲']:
        page.click_by_text('.kb-panel-tabs button', label)
        time.sleep(0.2)
        widths.append(page.eval("Math.round(document.querySelector('.kb-editor-sidebar').getBoundingClientRect().width)"))
    assert len(set(widths)) == 1, widths
    assert 300 <= widths[0] <= 340, widths

    aligned = page.eval("""(() => {
        const ai = document.querySelector('.kb-ai-bottom-panel').getBoundingClientRect();
        const canvas = document.querySelector('.kb-editor-canvas').getBoundingClientRect();
        return Math.abs(ai.width - canvas.width) <= 2 && Math.abs(ai.left - canvas.left) <= 2 && ai.top >= canvas.top;
    })()""")
    assert aligned is True
