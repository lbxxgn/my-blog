"""E2E：移动端「我的文章」展示本人私密内容 & 详情页正文配图自适应铺满容器宽度。"""
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

from .harness import login

pytestmark = pytest.mark.e2e


@contextmanager
def mobile_viewport(page, width=390, height=844):
    page.cdp.send(
        'Emulation.setDeviceMetricsOverride',
        {'width': width, 'height': height, 'deviceScaleFactor': 3, 'mobile': True},
    )
    try:
        yield
    finally:
        page.cdp.send('Emulation.clearDeviceMetricsOverride')


def test_mobile_my_posts_lists_private_notes_articles_and_drafts(page, seed, e2e_server):
    login(page, seed['admin_username'], seed['admin_password'])
    db_path = e2e_server['tmpdir'] / 'e2e.db'
    token = str(int(time.time() * 1000))
    titles = {
        'note': f'私密随记E2E{token}',
        'post': f'私密普通文章E2E{token}',
        'draft': f'私密草稿E2E{token}',
    }
    conn = sqlite3.connect(db_path)
    try:
        ids = {}
        for key, t, pub, typ in [
            ('note', titles['note'], 1, 'note'),
            ('post', titles['post'], 1, 'post'),
            ('draft', titles['draft'], 0, 'post'),
        ]:
            cur = conn.execute(
                "INSERT INTO posts (title, content, is_published, author_id, post_type, type, access_level, content_format) "
                "VALUES (?, '<p>正文内容</p>', ?, ?, 'blog', ?, 'private', 'html')",
                (t, pub, seed['admin_id'], typ),
            )
            ids[key] = cur.lastrowid
        conn.commit()
    finally:
        conn.close()

    try:
        # API 层
        pub_api = page.fetch_json('/mobile/my-posts?tab=published&per_page=40')
        assert pub_api['status'] == 200
        pub_ids = {p['id'] for p in pub_api['data']['posts']}
        assert ids['note'] in pub_ids and ids['post'] in pub_ids
        assert ids['draft'] not in pub_ids

        draft_api = page.fetch_json('/mobile/my-posts?tab=drafts&per_page=40')
        assert ids['draft'] in {p['id'] for p in draft_api['data']['posts']}

        # 真实移动端「我的文章」UI
        with mobile_viewport(page):
            page.goto('/')
            page.wait_for('!!document.querySelector(\'.nav-item[data-page="my-posts"]\')')
            page.eval('document.querySelector(\'.nav-item[data-page="my-posts"]\').click()')
            page.wait_for(f'document.getElementById("my-posts-list").innerText.includes({titles["post"]!r})')
            assert titles['note'] in page.eval('document.getElementById("my-posts-list").innerText')
    finally:
        conn = sqlite3.connect(db_path)
        try:
            placeholders = ','.join('?' for _ in ids)
            conn.execute(f'DELETE FROM posts WHERE id IN ({placeholders})', tuple(ids.values()))
            conn.commit()
        finally:
            conn.close()


def test_mobile_post_images_fill_content_width_despite_small_width_attr(page, seed, e2e_server):
    """回归：即使 <img> 带着旧缩略图的 width="164" 属性，手机详情页配图也应铺满正文容器宽。"""
    login(page, seed['admin_username'], seed['admin_password'])
    db_path = e2e_server['tmpdir'] / 'e2e.db'
    post_token = str(int(time.time() * 1000))
    from PIL import Image
    proj_root = Path(__file__).resolve().parents[2]
    imgs_dir = proj_root / 'static' / 'uploads' / 'images'
    imgs_dir.mkdir(parents=True, exist_ok=True)
    f1 = imgs_dir / f'e2e_imgw1_{post_token}.jpg'
    f2 = imgs_dir / f'e2e_imgw2_{post_token}.jpg'
    Image.new('RGB', (1600, 1000), (211, 84, 0)).save(f1, 'JPEG')
    Image.new('RGB', (1200, 1800), (22, 160, 133)).save(f2, 'JPEG')
    html_content = (
        f'<p><img src="/static/uploads/images/{f1.name}" width="164" height="102"></p>'
        f'<p><img src="/static/uploads/images/{f2.name}" width="164" height="246"></p>'
    )
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.execute(
            "INSERT INTO posts (title, content, is_published, author_id, post_type, type, access_level, content_format) "
            "VALUES ('E2E配图宽度测试私密记录', ?, 1, ?, 'blog', 'note', 'private', 'html')",
            (html_content, seed['admin_id']),
        )
        post_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()

    try:
        with mobile_viewport(page, width=390):
            page.goto(f'/post/{post_id}')
            page.wait_for("document.querySelectorAll('.post-content img').length === 2")
            page.wait_for('Array.from(document.querySelectorAll(".post-content img")).every(i => i.complete && i.naturalWidth > 0)')
            metrics = page.eval('''(() => {
                const c = document.querySelector('.post-content').getBoundingClientRect();
                return {
                    cw: c.width,
                    imgs: Array.from(document.querySelectorAll('.post-content img')).map(i => {
                        const r = i.getBoundingClientRect();
                        return {w: r.width, left: r.left, cl: c.left};
                    }),
                    vw: window.innerWidth,
                };
            })()''')
            for im in metrics['imgs']:
                assert abs(im['w'] - metrics['cw']) < 2.0, (im, metrics)
                assert im['w'] / metrics['vw'] > 0.85, (im, metrics)
    finally:
        for _f in (f1, f2):
            if _f.exists():
                _f.unlink()
        conn = sqlite3.connect(db_path)
        try:
            conn.execute('DELETE FROM posts WHERE id = ?', (post_id,))
            conn.commit()
        finally:
            conn.close()
