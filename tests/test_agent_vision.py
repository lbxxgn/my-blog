"""视觉多模态（第三梯队 8）：模型能力识别、图片安全加载、看图工具注入与降级回退测试。"""

import io
import json
import uuid
from pathlib import Path

import pytest
from PIL import Image

from backend.config import BASE_DIR
from backend.models import create_post, update_companion_settings
from backend.services.agent import vision as vis
from backend.services.agent.tools import execute_agent_tool


@pytest.fixture
def local_test_image():
    uploads = Path(BASE_DIR) / 'static' / 'uploads'
    uploads.mkdir(parents=True, exist_ok=True)
    name = f'pytest_vision_{uuid.uuid4().hex}.png'
    path = uploads / name
    im = Image.new('RGB', (1600, 900), (30, 120, 200))
    im.save(path, format='PNG')
    url = f'/static/uploads/{name}'
    try:
        yield path, url
    finally:
        path.unlink(missing_ok=True)


def test_model_supports_vision_matrix():
    for m in ('qwen-vl-max', 'qwen3-vl-plus', 'gpt-4o-mini', 'gpt-4.1', 'gpt-5', 'claude-3-5-sonnet-latest',
              'claude-sonnet-4-5', 'gemini-2.5-pro', 'glm-4.5v', 'deepseek-vl2', 'doubao-1.5-vision-pro'):
        assert vis.model_supports_vision(m), m
    for m in ('deepseek-chat', 'deepseek-reasoner', 'qwen-plus', 'text-embedding-3-small', 'paraformer-v2'):
        assert not vis.model_supports_vision(m), m


def test_vision_setting_modes_and_overrides(test_user):
    uid = test_user['id']
    settings = {'vision_enabled': 'auto'}
    assert vis.vision_enabled_for_user(uid, settings=settings, model_name='qwen-vl-max') is True
    assert vis.vision_enabled_for_user(uid, settings=settings, model_name='deepseek-chat') is False
    settings['vision_enabled'] = 'on'
    assert vis.vision_enabled_for_user(uid, settings=settings, model_name='deepseek-chat') is True
    settings['vision_enabled'] = 'off'
    assert vis.vision_enabled_for_user(uid, settings=settings, model_name='gpt-4o') is False

    update_companion_settings(uid, enabled=True, vision_enabled='on')
    assert vis.vision_enabled_for_user(uid, model_name='anything-custom') is True


def test_local_path_resolution_and_base64_encoding(local_test_image):
    path, url = local_test_image
    assert vis.resolve_local_upload_path(url) == path.resolve()
    assert vis.resolve_local_upload_path('/static/uploads/../../../.env') is None
    assert vis.resolve_local_upload_path('/static/uploads/..%2F..%2F.env') is None
    assert vis.resolve_local_upload_path('/etc/passwd') is None
    assert vis.resolve_local_upload_path('https://example.com/a.png') is None

    blocks, infos = vis.build_image_blocks([url, url, '/static/uploads/not-exist-xyz.png'])
    assert len(blocks) == 1 and len(infos) == 1
    b = blocks[0]['image_url']['url']
    assert b.startswith('data:image/jpeg;base64,')
    raw = __import__('base64').b64decode(b.split(',', 1)[1])
    loaded = Image.open(io.BytesIO(raw))
    assert max(loaded.size) <= vis.MAX_IMAGE_SIDE

    entries = vis.extract_image_entries(
        f'<p>前文</p><img src="{url}" alt="白板照片"><img src="data:image/svg+xml,xx">'
        '![](https://example.com/chart.png)'
    )
    assert len(entries) == 2 and entries[0]['alt'] == '白板照片' and entries[1]['url'].startswith('https://')


class _VisionLoopProvider:
    SUPPORTS_CHAT_TOOLS = True
    model = 'qwen-vl-max'

    def __init__(self, post_id, mode='tool_then_stream'):
        self.post_id = post_id
        self.mode = mode
        self.nonstream_calls = []
        self.stream_calls = []
        self.saw_image_in_stream = False
        self.saw_image_in_chat = False

    def chat_messages(self, messages, **kwargs):
        self.nonstream_calls.append((list(messages), kwargs))
        if self.mode == 'direct_text':
            last_c = messages[-1].get('content')
            if isinstance(last_c, list):
                self.saw_image_in_chat = any(p.get('type') == 'image_url' for p in last_c if isinstance(p, dict))
            return {'text': '我看到了图片里蓝色背景和表格。', 'tokens_used': 30}
        return {
            'text': '',
            'tool_calls': [{
                'id': 'vc1', 'type': 'function',
                'function': {'name': 'look_at_images', 'arguments': json.dumps({'source_type': 'blog', 'id': self.post_id})},
            }],
            'tokens_used': 30,
        }

    def chat_messages_stream(self, messages, **kwargs):
        self.stream_calls.append(list(messages))
        for m in messages:
            c = m.get('content')
            if isinstance(c, list) and any(isinstance(p, dict) and p.get('type') == 'image_url' for p in c):
                self.saw_image_in_stream = True
        yield {'type': 'delta', 'text': '图里是'}
        yield {'type': 'delta', 'text': '一块蓝色白板，上面写着 OKR。'}
        yield {'type': 'done', 'usage': {'tokens_used': 20, 'model': 'qwen-vl-max'}}


class TestLookImagesToolAndChat:
    def test_tool_requires_sink_and_respects_ownership(self, temp_db, test_user, test_admin_user, local_test_image):
        _p, url = local_test_image
        uid = test_user['id']
        pid = create_post('白板笔记', f'<p>记录</p><img src="{url}" alt="白板">', True, None, uid)
        priv_pid = create_post('别人私密图', f'<img src="{url}">', True, None, test_admin_user['id'], access_level='private')

        out_no_sink, _ = execute_agent_tool(uid, 'look_at_images', {'source_type': 'blog', 'id': pid})
        assert not json.loads(out_no_sink)['ok']

        sink = []
        out, rec = execute_agent_tool(uid, 'look_at_images', {'source_type': 'blog', 'id': pid}, image_sink=sink)
        data = json.loads(out)
        assert data['ok'] and len(sink) == 1 and rec['action'] == 'look_images'
        assert 'base64' not in json.dumps(rec) and 'base64' not in out

        out_priv, _ = execute_agent_tool(uid, 'look_at_images', {'source_type': 'blog', 'id': priv_pid}, image_sink=sink)
        assert not json.loads(out_priv)['ok']

    def test_chat_tool_loop_loads_images_into_vision_round(self, test_user, monkeypatch):
        from backend.services.companion.conversation import chat_general
        uploads = Path(BASE_DIR) / 'static' / 'uploads'
        path = uploads / f'pytest_loop_{uuid.uuid4().hex}.jpg'
        Image.new('RGB', (400, 300), (200, 60, 60)).save(path, format='JPEG')
        url = f'/static/uploads/{path.name}'
        try:
            uid = test_user['id']
            update_companion_settings(uid, enabled=True, include_private=False, vision_enabled='auto')
            pid = create_post('OKR 白板照片', f'<p>今天拍的季度目标白板</p><img src="{url}" alt="OKR白板">', True, None, uid)
            prov = _VisionLoopProvider(pid)
            monkeypatch.setattr('backend.services.agent.models.resolve_role_provider',
                                lambda u, role, provider=None: provider or prov)

            res = chat_general(uid, '那篇白板笔记的图里写了什么？', mode='chat', provider=prov, on_event=lambda e: None)
            assert res['answer'] == '图里是一块蓝色白板，上面写着 OKR。'
            assert prov.saw_image_in_stream is True
            tool_names = [t['function']['name'] for t in prov.nonstream_calls[0][1].get('tools') or []]
            assert 'look_at_images' in tool_names
            last_asst = [m for m in res['messages'] if m['role'] == 'assistant'][-1]
            # 审计 trace 落库但绝不能把 base64 存进数据库 meta_json
            raw_meta = json.dumps(last_asst['meta'], ensure_ascii=False)
            assert 'base64' not in raw_meta and 'tool_trace' in last_asst['meta']
        finally:
            path.unlink(missing_ok=True)

    def test_user_uploaded_image_direct_attach_and_disabled_notice(self, client, test_user, tmp_path):
        from backend.services.companion.conversation import chat_general
        uid = test_user['id']
        with client.session_transaction() as sess:
            sess['user_id'] = uid
            sess['username'] = test_user['username']

        buf = io.BytesIO()
        Image.new('RGB', (500, 400), (10, 200, 80)).save(buf, format='PNG')
        buf.seek(0)
        resp = client.post('/api/companion/upload-image', data={'image': (buf, 'shot.png')},
                           content_type='multipart/form-data')
        assert resp.status_code == 201, resp.get_data(as_text=True)
        url = resp.get_json()['url']
        local_file = Path(BASE_DIR) / url.lstrip('/')
        try:
            assert local_file.exists()

            # 开启看图：消息 content 为多模态 list 且存了 meta.images
            update_companion_settings(uid, enabled=True, include_private=False, vision_enabled='on')
            prov_on = _VisionLoopProvider(0, mode='direct_text')
            res = chat_general(uid, '这张图里有什么？', mode='chat', provider=prov_on, images=[url])
            assert prov_on.saw_image_in_chat is True
            last_user = [m for m in res['messages'] if m['role'] == 'user'][-1]
            assert last_user['meta']['images'] == [{'url': url}]

            # 关闭看图：不发送图片块，但上下文明确告知模型看不到图片
            update_companion_settings(uid, enabled=True, include_private=False, vision_enabled='off')
            prov_off = _VisionLoopProvider(0, mode='direct_text')
            res_off = chat_general(uid, '再看看这张图', mode='chat', provider=prov_off, images=[url])
            assert prov_off.saw_image_in_chat is False
            last_sent_user = prov_off.nonstream_calls[-1][0][-1]['content']
            assert isinstance(last_sent_user, str) and 'vision_unavailable_note' in last_sent_user
            assert res_off['answer']
        finally:
            local_file.unlink(missing_ok=True)

    def test_vision_rejection_falls_back_to_text(self, test_user):
        from backend.services.companion.conversation import chat_general
        uid = test_user['id']
        update_companion_settings(uid, enabled=True, include_private=False, vision_enabled='on')

        class _RejectVision:
            SUPPORTS_CHAT_TOOLS = False
            model = 'qwen-vl-max'
            calls = 0

            def chat_messages(self, messages, **kwargs):
                self.calls += 1
                has_img = any(isinstance(m.get('content'), list) for m in messages)
                if has_img:
                    err = RuntimeError('400 Bad Request: image_url not supported for this model')
                    err.status_code = 400
                    raise err
                return {'text': '文字方式回复成功。', 'tokens_used': 10}

            def generate_text(self, prompt, **kw):
                return {'text': '兜底生成文本回复。', 'tokens_used': 10}

        # 传一张本地不存在但能构造 block 的远程图 URL 触发真实 image_url content
        prov = _RejectVision()
        res = chat_general(uid, '看看这个链接的图 https://example.com/x.png', images=['https://example.com/x.png'],
                           mode='chat', provider=prov)
        assert prov.calls == 2  # 第一次含图被拒，第二次剥离图片成功
        assert res['answer'] == '文字方式回复成功。'
