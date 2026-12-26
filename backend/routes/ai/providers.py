"""用户 AI 供应商配置管理（多供应商密钥保存、切换当前模型、测试与删除）。"""

from flask import jsonify, request, session

from backend.ai_services import TagGenerator
from backend.auth_decorators import login_required
from backend.ai_services.url_guard import UnsafeBaseUrlError, validate_ai_base_url
from backend.logger import log_error, log_operation
from backend.models import (
    delete_user_ai_provider,
    get_provider,
    get_user_ai_provider,
    list_user_ai_providers,
    resolve_model_selection,
    save_user_ai_provider,
    set_active_user_ai_provider,
)

from . import ai_bp


def _payload():
    data = request.get_json(silent=True)
    if data is None:
        data = request.form.to_dict()
    return data


def _clean(value):
    return '' if value is None else str(value).strip()


def _field(data, *names):
    for name in names:
        if name in data:
            return data.get(name)
    return None


def _saved_provider_test_config(saved):
    return {
        'ai_tag_generation_enabled': True,
        'ai_provider': saved['provider'],
        'ai_api_key': saved['api_key'],
        'ai_model': saved['model'],
        'ai_base_url': saved.get('base_url'),
    }


@ai_bp.route('/providers', methods=['POST'])
@login_required
def save_ai_provider_config():
    """新增或编辑一条供应商配置（同一供应商只保留一条）。"""
    user_id = session.get('user_id')
    data = _payload()
    try:
        existing = None
        config_id_raw = data.get('id') or data.get('config_id')
        if config_id_raw not in (None, ''):
            try:
                config_id = int(config_id_raw)
            except (TypeError, ValueError):
                return jsonify({'success': False, 'error': '无效的配置 ID'}), 400
            existing = get_user_ai_provider(user_id, config_id, include_secret=True)
            if not existing:
                return jsonify({'success': False, 'error': '配置不存在'}), 404

        supplied_provider = _clean(_field(data, 'provider', 'ai_provider')).lower()
        if existing:
            if supplied_provider and supplied_provider != existing['provider']:
                return jsonify({
                    'success': False,
                    'error': '供应商不可修改，请删除该配置后重新添加',
                }), 400
            provider_slug = existing['provider']
        else:
            provider_slug = supplied_provider

        if not provider_slug:
            return jsonify({'success': False, 'error': '请选择 AI 供应商'}), 400

        provider = get_provider(provider_slug)
        if not provider:
            return jsonify({
                'success': False,
                'error': f'不支持的AI提供商: {provider_slug}',
            }), 400

        if not existing and not provider['enabled']:
            return jsonify({
                'success': False,
                'error': f'供应商 {provider["name"]} 已停用，暂时无法新增配置',
            }), 400

        if not existing:
            duplicate = next(
                (item for item in list_user_ai_providers(user_id)
                 if item['provider'] == provider_slug),
                None,
            )
            if duplicate:
                return jsonify({
                    'success': False,
                    'error': '该供应商已有配置，请直接编辑已有配置',
                }), 409

        model_supplied = 'model' in data or 'ai_model' in data
        if model_supplied:
            raw_model = _clean(_field(data, 'model', 'ai_model'))
        elif existing:
            raw_model = existing['model'] or ''
        else:
            raw_model = ''

        _, resolved_model, model_error = resolve_model_selection(provider_slug, raw_model)
        if model_error:
            unchanged = bool(existing) and raw_model == (existing['model'] or '')
            # 新增供应商密钥时先不强制填模型：内置供应商自动取默认模型，
            # 无可用默认模型的自定义供应商先保存密钥，随后在「选择模型」里指定。
            blank_new_custom = (
                not existing
                and not model_supplied
                and not raw_model
                and bool(provider['allow_custom_model'])
            )
            if not unchanged and not blank_new_custom:
                return jsonify({'success': False, 'error': model_error}), 400
            resolved_model = raw_model if (unchanged or blank_new_custom) else resolved_model
            if blank_new_custom:
                resolved_model = ''

        base_url_supplied = 'base_url' in data or 'ai_base_url' in data
        if base_url_supplied:
            base_url = _clean(_field(data, 'base_url', 'ai_base_url'))
        elif existing:
            base_url = _clean(existing.get('base_url'))
        else:
            base_url = ''

        if base_url:
            try:
                validate_ai_base_url(base_url)
            except UnsafeBaseUrlError as exc:
                return jsonify({'success': False, 'error': str(exc)}), 400

        if provider['requires_base_url'] and not base_url:
            return jsonify({
                'success': False,
                'error': f'{provider["name"]} 需要填写 Base URL',
            }), 400

        api_key = _clean(_field(data, 'api_key', 'ai_api_key'))
        if not api_key and not (existing and existing.get('api_key')):
            return jsonify({'success': False, 'error': '请填写 API 密钥'}), 400

        activate = bool(data.get('activate'))
        if existing:
            if existing['is_active']:
                activate = True
            elif activate and not provider['enabled']:
                return jsonify({
                    'success': False,
                    'error': f'供应商 {provider["name"]} 已停用，无法设为当前使用',
                }), 400
        if not resolved_model:
            activate = False

        try:
            saved = save_user_ai_provider(
                user_id,
                provider_slug,
                resolved_model,
                api_key=api_key or None,
                base_url=base_url or None,
                config_id=existing['id'] if existing else None,
                activate=activate,
            )
        except LookupError as exc:
            return jsonify({'success': False, 'error': str(exc)}), 404
        except ValueError as exc:
            status = 409 if '已有配置' in str(exc) else 400
            return jsonify({'success': False, 'error': str(exc)}), status

        log_operation(
            user_id, session.get('username'),
            f"{'更新' if existing else '新增'}AI供应商配置: {provider_slug}/{resolved_model}",
        )
        return jsonify({
            'success': True,
            'id': saved['id'],
            'active': saved['is_active'],
            'message': 'AI 供应商配置已更新' if existing else 'AI 供应商配置已保存',
        })

    except Exception as exc:
        log_error(exc, context='保存AI供应商配置失败')
        return jsonify({'success': False, 'error': '配置保存失败，请稍后重试'}), 500


@ai_bp.route('/providers/<int:config_id>/activate', methods=['POST'])
@login_required
def activate_ai_provider_config(config_id):
    """把一条已保存配置设为当前使用模型。"""
    user_id = session.get('user_id')
    try:
        saved = get_user_ai_provider(user_id, config_id, include_secret=True)
        if not saved:
            return jsonify({'success': False, 'error': '配置不存在'}), 404
        provider = get_provider(saved['provider'])
        if not provider or not provider['enabled']:
            return jsonify({'success': False, 'error': '该供应商已停用，无法设为当前使用'}), 400
        if not saved.get('api_key'):
            return jsonify({'success': False, 'error': '该配置还没有 API 密钥'}), 400
        if not saved.get('model'):
            return jsonify({'success': False, 'error': '请先为该供应商选择模型'}), 400

        result = set_active_user_ai_provider(user_id, config_id)
        if not result:
            return jsonify({'success': False, 'error': '配置不存在'}), 404
        log_operation(
            user_id, session.get('username'),
            f"切换AI当前模型: {saved['provider']}/{saved['model']}",
        )
        return jsonify({
            'success': True,
            'active_id': result['id'],
            'message': '已切换当前使用的模型',
        })
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    except Exception as exc:
        log_error(exc, context='切换AI供应商配置失败')
        return jsonify({'success': False, 'error': '切换失败，请稍后重试'}), 500


@ai_bp.route('/providers/<int:config_id>/delete', methods=['POST', 'DELETE'])
@login_required
def delete_ai_provider_config(config_id):
    """删除一条已保存配置；删除当前配置会自动切换到剩余配置。"""
    user_id = session.get('user_id')
    try:
        result = delete_user_ai_provider(user_id, config_id)
        if not result:
            return jsonify({'success': False, 'error': '配置不存在'}), 404
        log_operation(user_id, session.get('username'), f'删除AI供应商配置: {config_id}')
        return jsonify({
            'success': True,
            'message': '配置已删除',
            'active_id': result['active']['id'] if result['active'] else None,
        })
    except Exception as exc:
        log_error(exc, context='删除AI供应商配置失败')
        return jsonify({'success': False, 'error': '删除失败，请稍后重试'}), 500


@ai_bp.route('/providers/<int:config_id>/test', methods=['POST'])
@login_required
def test_saved_ai_provider_config(config_id):
    """测试一条已保存配置的连接（使用已保存密钥）。"""
    user_id = session.get('user_id')
    try:
        saved = get_user_ai_provider(user_id, config_id, include_secret=True)
        if not saved:
            return jsonify({'success': False, 'message': '配置不存在'}), 404
        if not saved.get('api_key'):
            return jsonify({'success': False, 'message': '该配置还没有 API 密钥'})
        if not saved.get('model'):
            return jsonify({'success': False, 'message': '请先为该供应商选择模型'}), 400
        return jsonify(TagGenerator.test_user_config(_saved_provider_test_config(saved)))
    except Exception as exc:
        return jsonify({'success': False, 'message': f'测试失败: {exc}'})

@ai_bp.route('/providers/<int:config_id>/model', methods=['POST'])
@login_required
def update_ai_provider_model(config_id):
    """只更新某条供应商配置选用的模型，不改动该供应商已保存的密钥与 Base URL。"""
    user_id = session.get('user_id')
    data = _payload()
    model_input = _clean(_field(data, 'model', 'ai_model'))
    activate = bool(data.get('activate'))
    try:
        existing = get_user_ai_provider(user_id, config_id, include_secret=True)
        if not existing:
            return jsonify({'success': False, 'error': '配置不存在'}), 404
        provider = get_provider(existing['provider'])
        if not provider or not provider['enabled']:
            return jsonify({
                'success': False,
                'error': f'供应商 {existing["provider"]} 已停用，无法切换模型',
            }), 400
        _, resolved_model, model_error = resolve_model_selection(
            existing['provider'], model_input)
        if model_error:
            return jsonify({'success': False, 'error': model_error}), 400
        if not existing['is_active'] and not any(
                item['is_active'] for item in list_user_ai_providers(user_id)):
            activate = True
        saved = save_user_ai_provider(
            user_id,
            existing['provider'],
            resolved_model,
            api_key=None,
            base_url=existing.get('base_url'),
            config_id=config_id,
            activate=activate,
        )
        log_operation(
            user_id, session.get('username'),
            f"选择AI供应商模型: {existing['provider']}/{resolved_model}",
        )
        return jsonify({
            'success': True,
            'id': saved['id'],
            'model': saved['model'],
            'active': saved['is_active'],
            'message': '模型选择已保存',
        })
    except LookupError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 404
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    except Exception as exc:
        log_error(exc, context='更新AI供应商模型失败')
        return jsonify({'success': False, 'error': '保存模型失败，请稍后重试'}), 500
