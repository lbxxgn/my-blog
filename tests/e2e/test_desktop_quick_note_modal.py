"""P0 回归：桌面端「记一笔/私密随记」弹窗布局与命令面板快速记录入口。"""

import json
import uuid

import pytest

from .harness import login

pytestmark = pytest.mark.e2e


def _force_desktop_viewport(page, width=1440, height=900):
    page.cdp.send('Emulation.setDeviceMetricsOverride', {
        'width': width, 'height': height, 'deviceScaleFactor': 1, 'mobile': False,
    })


def _clear_viewport(page):
    try:
        page.cdp.send('Emulation.clearDeviceMetricsOverride', {})
    except Exception:
        pass


def test_desktop_quick_note_modal_layout_and_error_resilience(page, seed):
    try:
        _force_desktop_viewport(page, 1440, 900)
        login(page, seed['admin_username'], seed['admin_password'])
        page.goto('/agent')
        page.click('#open-quick-note-btn')
        page.wait_for(
            "document.getElementById('mobileEditorPanel').classList.contains('show')"
            " && getComputedStyle(document.getElementById('mobileEditorPanel')).flexDirection === 'column'"
        )

        geom = page.eval(
            """(function() {
                const panel = document.getElementById('mobileEditorPanel').getBoundingClientRect();
                const header = document.querySelector('#mobileEditorPanel .mobile-editor-header').getBoundingClientRect();
                const ta = document.getElementById('mobileEditorTextarea').getBoundingClientRect();
                const shell = document.querySelector('#mobileEditorPanel .mobile-editor-bottom-shell').getBoundingClientRect();
                return {
                    innerWidth: window.innerWidth,
                    panelLeft: panel.left, panelRight: panel.right, panelWidth: panel.width,
                    panelCenter: (panel.left + panel.right) / 2,
                    headerBottom: header.bottom,
                    taTop: ta.top, taBottom: ta.bottom, taWidth: ta.width,
                    shellTop: shell.top, shellWidth: shell.width,
                    taDisplay: getComputedStyle(document.getElementById('mobileEditorTextarea')).display,
                };
            })()"""
        )
        assert geom['taDisplay'] != 'none', geom
        assert geom['panelWidth'] >= 550, geom
        assert abs(geom['panelCenter'] - geom['innerWidth'] / 2) < 5, geom
        # 纵向流式布局：header 在上，正文输入框居中且足够宽，底部工具栏在下方
        assert geom['taTop'] >= geom['headerBottom'] - 1, geom
        assert geom['taWidth'] >= 500, f'桌面正文输入框宽度过窄: {geom}'
        assert geom['shellTop'] >= geom['taBottom'] - 10, geom
        assert geom['shellWidth'] >= 550, geom

        # 可正常输入文字并启用记录按钮
        marker = 'modal-e2e-' + uuid.uuid4().hex[:6]
        page.set_value('#mobileEditorTextarea', f'桌面弹窗输入验证 {marker}')
        page.wait_for('!document.getElementById("mobileEditorPublish").disabled')

        # 注入长错误状态文本，验证不会把输入框和按钮挤压塌陷
        page.eval(
            """(function() {
                const st = document.getElementById('mobileEditorStatus');
                st.textContent = '模拟一段非常长的错误提示信息：无法连接到远程服务或权限被拒绝，请检查当前网络配置后重试（这是一段用于验证布局不挤压的长文本）';
                st.classList.add('show', 'is-error');
            })()"""
        )
        after_err = page.eval(
            """(function() {
                const ta = document.getElementById('mobileEditorTextarea').getBoundingClientRect();
                const seg = document.getElementById('mobileEditorAccessSeg').getBoundingClientRect();
                const save = document.getElementById('mobileEditorSaveDraft').getBoundingClientRect();
                const pub = document.getElementById('mobileEditorPublish').getBoundingClientRect();
                return {taWidth: ta.width, segWidth: seg.width, saveWidth: save.width, pubWidth: pub.width, saveRight: save.right, pubLeft: pub.left};
            })()"""
        )
        assert after_err['taWidth'] >= 500, f'长报错后输入框宽度塌陷: {after_err}'
        assert after_err['segWidth'] >= 140, f'权限切换按钮组被挤压: {after_err}'
        assert after_err['saveWidth'] >= 40 and after_err['pubWidth'] >= 60, after_err
        assert after_err['saveRight'] <= after_err['pubLeft'] + 2, f'保存与发布按钮重叠: {after_err}'
    finally:
        _clear_viewport(page)


def test_command_palette_quick_record_opens_private_modal_and_saves(page, seed):
    try:
        _force_desktop_viewport(page, 1440, 900)
        login(page, seed['admin_username'], seed['admin_password'])
        page.goto('/')

        page.eval('window.CommandPalette.open()')
        page.wait_for("document.querySelector('.cmdk-input') && window.CommandPalette.isOpen()")
        page.set_value('.cmdk-input', '记一条随记')
        page.wait_for(
            "Array.from(document.querySelectorAll('.cmdk-item')).some(e => e.innerText.includes('记一条随记'))"
        )
        # 点击匹配到的「记一条随记」动作
        clicked = page.eval(
            """(function() {
                const items = Array.from(document.querySelectorAll('.cmdk-item'));
                const target = items.find(e => e.innerText.includes('记一条随记'));
                if (!target) return false;
                target.click();
                return true;
            })()"""
        )
        assert clicked is True

        # 原地弹出随记窗口：不跳转到知识库，且命令面板已关闭
        assert page.path() == '/', page.path()
        page.wait_for("!window.CommandPalette.isOpen()")
        page.wait_for("document.getElementById('mobileEditorPanel').classList.contains('show')")
        page.wait_for("document.activeElement && document.activeElement.id === 'mobileEditorTextarea'")

        # 默认是私密记录，直接输入并保存闭环
        pub_text = page.eval("document.getElementById('mobileEditorPublish').innerText")
        assert '私密' in pub_text, pub_text

        marker = 'palette-private-' + uuid.uuid4().hex[:8]
        page.set_value('#mobileEditorTextarea', f'通过命令面板记下的私密内容 {marker}')
        page.wait_for('!document.getElementById("mobileEditorPublish").disabled')
        page.click('#mobileEditorPublish')
        page.wait_for("!document.getElementById('mobileEditorPanel').classList.contains('show')", timeout=20)

        # 拉取统一随记列表验证已落库且为私密
        page.wait_for_async(
            f"""(async function() {{
                const res = await fetch('/api/agent/journal?limit=20', {{credentials: 'same-origin'}});
                const data = await res.json();
                const items = data.entries || data.items || data.journal || [];
                return items.some(function(e) {{ return (e.clean_text || '').indexOf({json.dumps(marker)}) !== -1; }});
            }})()""",
            timeout=15,
        )
    finally:
        _clear_viewport(page)
