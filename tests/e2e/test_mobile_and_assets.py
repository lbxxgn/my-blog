"""端到端：移动端两条鉴权链路、全站关键页面静态资源与浏览器搜索分页。"""

import io
import json
import urllib.parse
from pathlib import Path

import pytest
import requests
from PIL import Image

from .harness import login

pytestmark = pytest.mark.e2e

PROJECT_ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / 'pyproject.toml').is_file()
)


def test_mobile_session_and_apikey_upload_boundaries(page, e2e_server, seed):
    base = e2e_server['base_url']

    # 匿名请求 session 接口返回 401
    anon = requests.get(f'{base}/mobile/my-posts', timeout=10)
    assert anon.status_code == 401

    # 登录后 session 接口返回当前用户文章列表
    page_anon = page.eval(
        "(async () => { const r = await fetch('/mobile/my-posts', { credentials: 'same-origin' }); return r.status; })()",
        await_promise=True,
    )
    assert page_anon == 401

    login(page, seed['admin_username'], seed['admin_password'])
    mine = page.fetch_json('/mobile/my-posts?tab=published')
    assert mine['status'] == 200
    assert mine['data']['success'] is True
    assert len(mine['data']['posts']) >= 2

    # mobile_bp（/mobile/upload）通过 API Key 上传真实 PNG，无需浏览器 CSRF
    buf = io.BytesIO()
    Image.new('RGB', (48, 32), (60, 120, 180)).save(buf, format='PNG')
    png_bytes = buf.getvalue()
    uploaded = requests.post(
        f'{base}/mobile/upload',
        headers={'X-API-Key': seed['api_key']},
        files={'file': ('e2e-mobile.png', png_bytes, 'image/png')},
        timeout=30,
    )
    assert uploaded.status_code == 200, uploaded.text
    data = uploaded.json()
    assert data['success'] and data['url'], data

    img_url = data['url'] if data['url'].startswith('http') else base + data['url']
    fetched = requests.get(img_url, timeout=10)
    assert fetched.status_code == 200
    assert fetched.headers.get('content-type', '').startswith('image/')
    assert len(fetched.content) > 0


def test_key_pages_all_local_scripts_and_stylesheets_return_200(page, seed, frontend_built):
    assert frontend_built, 'E2E requires built Vite assets (npm run build)'
    login(page, seed['admin_username'], seed['admin_password'])

    paths = [
        '/',
        f"/post/{seed['post_id']}",
        '/search?q=e2e-marker',
        '/admin',
        '/admin/new',
        '/knowledge/',
        '/knowledge/doc/new',
        '/agent',
        '/companion',
        '/review',
    ]
    for path in paths:
        page.goto(path)
        page.wait_for("document.readyState === 'complete'")
        results = page.eval(
            """
            (async function() {
                const urls = Array.from(new Set(
                    Array.from(document.querySelectorAll('script[src], link[rel="stylesheet"][href]'))
                        .map(el => el.src || el.href)
                        .filter(u => new URL(u).origin === location.origin)
                ));
                return await Promise.all(urls.map(async (u) => {
                    try {
                        const r = await fetch(u, { cache: 'no-store' });
                        return { url: u, status: r.status };
                    } catch (e) {
                        return { url: u, status: 0, error: String(e) };
                    }
                }));
            })()
            """,
            await_promise=True,
        )
        assert results, f'{path} 页面未发现任何同源 JS/CSS 资源'
        bad = [r for r in results if r['status'] != 200]
        assert not bad, f'{path} 存在加载失败的前端资源: {bad}'
        if path == '/knowledge/doc/new':
            assert any('/static/frontend/' in r['url'] for r in results), (
                f'知识库编辑器页未加载 Vite 构建产物: {results}'
            )


def test_search_pagination_pages_disjoint_in_real_browser(page, seed, e2e_server):
    # 在独立 E2E 库的当前测试内临时插入 25 篇数据，finally 按精确 ID 硬删除还原，
    # 不污染共享 session 级种子里首页/分类/游标测试的排序与分页假设。
    import sqlite3
    from datetime import datetime, timedelta

    db_file = Path(e2e_server['tmpdir']) / 'e2e.db'
    query = seed.get('search_pagination_query', '海苔分页词')
    q = urllib.parse.quote(query)
    base_dt = datetime(2026, 1, 1, 12, 0, 0)

    conn = sqlite3.connect(db_file, timeout=15)
    created_ids = []
    try:
        for i in range(25):
            created_at = (base_dt + timedelta(seconds=i)).strftime('%Y-%m-%d %H:%M:%S')
            cur = conn.execute(
                'INSERT INTO posts (title, content, is_published, author_id, post_type, type, access_level, created_at) '
                'VALUES (?, ?, 1, ?, ?, ?, ?, ?)',
                (
                    f'海苔分页词第{i:02d}篇', '<p>浏览器分页验证专用内容。</p>',
                    seed['admin_id'], 'blog', 'post', 'public', created_at,
                ),
            )
            created_ids.append(cur.lastrowid)
        conn.commit()

        login(page, seed['admin_username'], seed['admin_password'])

        def titles_for(page_num):
            page.goto(f'/search?q={q}&per_page=20&page={page_num}')
            page.wait_for("document.readyState === 'complete'")
            return page.eval(
                """
                (function(query) {
                    return Array.from(document.querySelectorAll('.post-card h2'))
                        .map(h => h.textContent.replace(/\\s+/g, ' ').trim())
                        .filter(t => t.includes(query));
                })(%s)
                """ % json.dumps(query)
            )

        t1 = titles_for(1)
        t2 = titles_for(2)
        t3 = titles_for(3)

        assert len(t1) == 20, t1
        assert len(t2) == 5, t2
        assert len(t3) == 0, t3
        assert set(t1).isdisjoint(t2)
        assert len(set(t1) | set(t2)) == 25
    finally:
        if created_ids:
            placeholders = ','.join('?' for _ in created_ids)
            conn.execute(f'DELETE FROM posts WHERE id IN ({placeholders})', created_ids)
            conn.commit()
        conn.close()
