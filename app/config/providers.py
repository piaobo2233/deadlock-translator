"""Provider defaults are suggestions; custom endpoint/model remain editable."""
from urllib.parse import urlsplit

DEEPSEEK = dict(endpoint='https://api.deepseek.com/chat/completions', model='deepseek-flash')
FREE_ENDPOINT = 'https://api.mymemory.translated.net/get'
PRESETS = {
    'mymemory': dict(endpoint=FREE_ENDPOINT, model='MyMemory'),
    'deepseek': DEEPSEEK,
    'dashscope': dict(endpoint='https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions', model='qwen-plus'),
    'openrouter': dict(endpoint='https://openrouter.ai/api/v1/chat/completions', model='openrouter/free'),
}
MODEL_CHOICES = {
    'mymemory': ('MyMemory',),
    'deepseek': ('deepseek-flash', 'deepseek-v4-pro'),
    'dashscope': ('qwen-plus', 'qwen-max'),
    'openrouter': ('openrouter/free',),
}
PROVIDERS = {'mymemory': 'MyMemory · 免费免密钥', 'deepseek': 'DeepSeek',
             'dashscope': '阿里云百炼（北京）', 'openrouter': 'OpenRouter', 'custom': '自定义兼容接口'}


def provider_label(config):
    key = config.get('provider')
    if key in PRESETS and config.get('endpoint') == PRESETS[key]['endpoint']:
        return PROVIDERS[key]
    return PROVIDERS['custom']


def draft_config(active, endpoint, model, key):
    endpoint = endpoint.strip()
    key = key.strip()
    if endpoint == FREE_ENDPOINT:
        credential, source = '', 'free'
    elif key:
        credential, source = key, 'draft'
    elif endpoint == active['endpoint']:
        credential, source = active['api_key'], getattr(active, 'key_source', 'config')
    else:
        credential, source = '', 'none'
    return dict(active, endpoint=endpoint, model=model.strip(), api_key=credential, _test_key_source=source)


def valid_endpoint(value):
    try:
        url = urlsplit(value)
        return bool(url.scheme in {'http', 'https'} and url.hostname and not url.username
                    and not url.password and not url.fragment)
    except ValueError:
        return False


def test_connection(config, *, root):
    """One bounded request, only invoked by the user's test button; no retries."""
    if not valid_endpoint(config.get('endpoint', '')) or not config.get('model', '').strip():
        return False, '请填写有效接口地址和模型'
    from app.config.credentials import is_key_placeholder
    if config['endpoint'] != FREE_ENDPOINT and (not config.get('api_key') or is_key_placeholder(config['api_key'])):
        return False, '请先填写有效 API Key，不能使用掩码或占位文字'
    import time
    import uuid
    from app.storage import store
    from app.storage.requests import RequestJournal
    from app.translation.manual import ManualEngine
    runtime = store.read_json(store.data_path(root, 'runtime.json'), {})
    runtime = runtime if isinstance(runtime, dict) else {}
    fresh = type(runtime.get('at')) in (int,float) and 0 <= time.time()-runtime['at'] < 10
    if fresh and runtime.get('hard_offline'):
        return False, '当前助手以严格离线方式运行，请退出离线模式后测试连接'
    free = config['endpoint'] == FREE_ENDPOINT
    draft = dict(config, translate_api=True, send_target='en', receive_target='zh-Hans')
    if fresh and runtime.get('request_session_id'):
        draft['_request_session_id'] = runtime['request_session_id']
    engine = ManualEngine(root, draft, outgoing=not free)
    if free:
        engine.TIMEOUT = 8.0  # A manual check can wait longer than the live overlay.
    else:
        engine.system_prompt = 'Reply with OK only.'
    engine.journal = RequestJournal(store.data_path(root, 'requests'), query_scope=dict(
        source_language='en', target_language='zh-Hans' if free else 'en',
        domain='deadlock-connection-' + uuid.uuid4().hex))
    engine.usage.attach_requests(engine.journal, session_id=draft.get('_request_session_id',''))
    result = engine.translate_result('Please wait near the shop.' if free else 'Connection test')
    if result.successful:
        return True, '连接成功，已收到中文测试译文' if free else '连接成功，接口已返回有效响应'
    return False, result.reason
