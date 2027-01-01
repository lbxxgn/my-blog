"""离线推送通道（Server酱 / Telegram / 通用 Webhook）与定时提醒派发。"""

import json
import logging
import os
import urllib.error
import urllib.request

from backend.ai_services.url_guard import validate_ai_base_url
from backend.models.agent_platform import (
    finish_reminder_dispatch,
    get_agent_preferences,
    get_agent_reminder,
)

logger = logging.getLogger(__name__)

MAX_NOTIFY_RESPONSE_BYTES = 65536


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """禁止自动跟随重定向，避免 30x 跳向内网/云元数据或泄露 Telegram Bot Token。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _notify_allow_private():
    """默认禁止推送至私网/回环/CGNAT 等内网地址；私有化部署可显式环境变量开启 RFC1918 私网推送。"""
    return os.environ.get('AGENT_NOTIFY_ALLOW_PRIVATE', '').lower() in ('true', '1', 'yes')


def _validate_notify_url(url):
    return validate_ai_base_url(url, allow_private=_notify_allow_private())


def _http_post(url, body_bytes, headers):
    req = urllib.request.Request(url, data=body_bytes, headers=headers, method='POST')
    opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        resp = opener.open(req, timeout=12)
    except urllib.error.HTTPError as exc:
        # 30x 因禁跳转也会以 HTTPError 形式返回：按非 2xx 失败处理，绝不访问 Location
        raw = exc.read(MAX_NOTIFY_RESPONSE_BYTES).decode('utf-8', errors='replace') if exc.fp else ''
        return exc.code, raw, _safe_json(raw)

    with resp:
        raw = resp.read(MAX_NOTIFY_RESPONSE_BYTES).decode('utf-8', errors='replace')
        status = getattr(resp, 'status', 200) or 200
    return status, raw, _safe_json(raw)


def _safe_json(raw):
    try:
        data = json.loads(raw) if raw else {}
    except (json.JSONDecodeError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def send_user_notification(user_id, title, text, url=''):
    """向用户配置的离线渠道推送一条通知；未配置返回 skipped，异常返回 sent=False 不抛出。"""
    prefs = get_agent_preferences(user_id)
    provider = (prefs.get('notify_provider') or '').strip()
    webhook = (prefs.get('notify_webhook_url') or '').strip()
    if not provider:
        return {'sent': False, 'skipped': True, 'provider': '', 'reason': '未开启离线推送渠道'}
    if provider != 'telegram' and not webhook:
        return {'sent': False, 'skipped': True, 'provider': provider, 'error': '未填写 Webhook 地址或 SendKey'}

    title = (str(title or '提醒') or '提醒')[:60]
    text = str(text or '')[:1800]
    try:
        if provider == 'serverchan':
            endpoint = webhook
            if not endpoint.startswith(('http://', 'https://')):
                endpoint = f'https://sctapi.ftqq.com/{endpoint.strip()}.send'
            _validate_notify_url(endpoint)
            from urllib.parse import urlencode
            body = urlencode({'title': title, 'desp': text}).encode('utf-8')
            status, raw, parsed = _http_post(endpoint, body, {'Content-Type': 'application/x-www-form-urlencoded'})
            ok = 200 <= status < 300 and (not parsed or parsed.get('code') in (0, None) or parsed.get('errno') == 0)
            result = {'sent': ok, 'provider': provider, 'status': status}
            if not ok:
                result['error'] = f'推送服务返回 HTTP {status}'
            return result

        if provider == 'telegram':
            token = webhook
            if token.startswith('https://api.telegram.org/bot'):
                endpoint = token.rstrip('/')
            else:
                if not token or ':' not in token:
                    return {'sent': False, 'provider': provider, 'error': 'Telegram Bot Token 格式不正确（应为 数字:字母串，或完整 API 地址）'}
                endpoint = f'https://api.telegram.org/bot{token.strip()}/sendMessage'
            _validate_notify_url(endpoint)
            chat_id = (prefs.get('notify_telegram_chat_id') or '').strip()
            if not chat_id:
                return {'sent': False, 'provider': provider, 'error': '未填写 Telegram chat_id'}
            body = json.dumps({
                'chat_id': chat_id,
                'text': f'{title}\n\n{text}',
                'disable_web_page_preview': True,
            }, ensure_ascii=False).encode('utf-8')
            status, raw, parsed = _http_post(endpoint, body, {'Content-Type': 'application/json'})
            ok = 200 <= status < 300 and parsed.get('ok', True) is not False
            result = {'sent': ok, 'provider': provider, 'status': status}
            if not ok:
                result['error'] = f'Telegram 返回 HTTP {status}'
            return result

        # generic webhook
        _validate_notify_url(webhook)
        body = json.dumps({
            'title': title, 'text': text, 'content': text, 'url': url,
        }, ensure_ascii=False).encode('utf-8')
        status, raw, _parsed = _http_post(webhook, body, {'Content-Type': 'application/json'})
        ok = 200 <= status < 300
        result = {'sent': ok, 'provider': provider, 'status': status}
        if not ok:
            result['error'] = f'Webhook 返回 HTTP {status}（未跟随重定向）' if 300 <= status < 400 else f'Webhook 返回 HTTP {status}'
        return result
    except Exception as exc:
        logger.warning('发送离线通知失败 user=%s provider=%s: %s', user_id, provider, exc)
        return {'sent': False, 'provider': provider, 'error': str(exc)[:200]}


def dispatch_reminder_by_id(reminder_id):
    """执行一条提醒：写入伴侣对话流（应用内必达）+ 推送离线渠道；幂等防重。"""
    rem = get_agent_reminder(reminder_id)
    if not rem:
        return {'skipped': True, 'reason': '提醒不存在'}
    if rem['status'] not in ('pending', 'sending'):
        return {'skipped': True, 'reason': f"提醒状态已为 {rem['status']}"}
    user_id = rem['user_id']
    from backend.utils.timezone import utc_to_local
    remind_local = utc_to_local(rem['remind_at'], fmt='%Y-%m-%d %H:%M')
    repeat_label = rem.get('repeat_label') or ''
    text = f"到点提醒：{rem['content']}\n（{repeat_label + ' · ' if repeat_label else ''}本次触发：{remind_local}）"

    message_id = None
    try:
        from backend.models import add_companion_message, get_or_create_general_conversation
        conv = get_or_create_general_conversation(user_id)
        msg = add_companion_message(
            conv['id'], 'assistant', text, kind='proactive',
            meta={'reminder_id': reminder_id, 'remind_at': remind_local, 'repeat_label': repeat_label},
        )
        message_id = msg['id']
    except Exception as exc:
        logger.warning('提醒写入对话流失败: reminder=%s error=%s', reminder_id, exc)

    push_result = send_user_notification(user_id, '⏰ 你的定时提醒', text, url='/agent')
    finish_reminder_dispatch(reminder_id, ok=True)
    return {'sent': True, 'reminder_id': reminder_id, 'message_id': message_id, 'push': push_result}
