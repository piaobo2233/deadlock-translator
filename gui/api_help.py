"""Shared configuration steps and verified official provider links."""
import webbrowser

from gui.appearance import panel, text
from gui.theme import COLORS as C
from app.config.providers import MODEL_CHOICES, PRESETS, PROVIDERS, FREE_ENDPOINT

KEY_URL = 'https://platform.deepseek.com/api_keys'
DOCS_URL = 'https://api-docs.deepseek.com/zh-cn/'
OFFICIAL = {
    PROVIDERS['mymemory']: ('免费额度说明', 'https://mymemory.translated.net/doc/usagelimits.php'),
    PROVIDERS['deepseek']: ('DeepSeek 官方密钥', KEY_URL),
    PROVIDERS['dashscope']: ('百炼接入说明', 'https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope'),
    PROVIDERS['openrouter']: ('OpenRouter 免费模型说明', 'https://openrouter.ai/openrouter/free'),
}


def bind_presets(combo, provider, model_box, model, entry, key, endpoint_entry, endpoint, hint):
    def refresh():
        free = provider.get() == PROVIDERS['mymemory']
        for widget in (model_box, entry, endpoint_entry):
            widget.configure(state='disabled' if free else 'normal')
        if free:
            hint.configure(text='免密钥 · 每日匿名额度 5,000 字符，每句最多 500 字节')
        else:
            hint.configure(text='密钥仅用于保存时的接口地址。更换地址请填写对应密钥。')
        provider_id = next((name for name, label in PROVIDERS.items() if label == provider.get()), 'custom')
        model_box.configure(values=MODEL_CHOICES.get(provider_id, ()))
        return PRESETS.get(provider_id)

    def select(_event=None):
        preset = refresh()
        key.set('')
        if preset:
            model.set(preset['model'])
            endpoint.set(preset['endpoint'])
        elif endpoint.get() == FREE_ENDPOINT:
            endpoint.set('')
            model.set('')
    combo.bind('<<ComboboxSelected>>', select, add='+')
    refresh()
    return select, refresh


def configuration_summary(config):
    from gui.secret_entry import SOURCE_LABELS
    credential = '免费免密钥' if config['endpoint'] == FREE_ENDPOINT else SOURCE_LABELS[config.key_source]
    return ('当前服务 · '+config['model']+' · '+credential+' · 联网翻译'+('已开启' if config['translate_api'] else '已关闭')+
            '。开启后会将待翻译的聊天正文发给所选服务。')


def build_help(parent, app, config, provider, *, state=None):
    from gui.workspace import fold
    if state is None:
        state = text(parent, app.th,
            configuration_summary(config), small=True, muted=True,
            wraplength=720, justify='left')
        state.pack(anchor='w',fill='x',pady=(0,8))
        state.bind('<Configure>',lambda event:state.configure(wraplength=max(180,event.width-8)))
    def open_url(url):
        try:
            if not webbrowser.open(url):raise OSError('browser unavailable')
        except OSError:
            app.set_status('无法打开浏览器；官方入口：'+url,C['warn'])
    def build(body):
        text(body, app.th, '① 选择服务：预设会填入地址与模型。自定义接口按服务商文档填写。\n'
            '② MyMemory 可直接使用。其他服务填入自己申请的 API Key。\n'
            '③ 测试使用当前输入。验证成功后点保存，游戏翻译才会使用新密钥。\n'
            '接口用于词库未命中的翻译和发言翻译；账号额度、模型权限与收费以服务商后台为准。',
            small=True, muted=True, wraplength=720, justify='left').pack(anchor='w')
        links = panel(body,app.th);links.pack(anchor='w',pady=(8,0))
        key = app.th.link(links,'官方说明 ↗',lambda:open_url(OFFICIAL[provider.get()][1]))
        def refresh(*_):
            if provider.get() in OFFICIAL:
                key.configure(text=OFFICIAL[provider.get()][0]+' ↗')
                key.pack(side='left')
            else:
                key.pack_forget()
        provider.trace_add('write',refresh);refresh()
    button, body, toggle = fold(parent, app, '接口配置步骤与官方入口', build)
    if config.key_source == 'none' and app.current == 'onboarding':toggle()
    return state


def failure_help(reason, source=''):
    """Explain only evidenced failures, without guessing a balance or diagnosis."""
    if 'HTTP 401' in reason:
        if source == 'environment':
            return '服务拒绝了环境变量中的密钥。请在输入框粘贴该服务签发的 Key，再测试。'
        return '服务拒绝了本次使用的密钥。请检查 Key 是否属于此接口，以及是否已撤销。'
    if 'HTTP 402' in reason:return '服务返回额度不足；请到对应官方后台核对账户状态。'
    if 'HTTP 404' in reason:return '请按服务商文档核对完整接口地址与模型名称。'
    if 'HTTP 429' in reason:return '服务正在限流；稍后手动测试，避免连续点击。'
    if 'HTTP 400' in reason:return '服务拒绝了请求参数；请核对模型与接口格式。'
    if '超时' in reason or 'timeout' in reason.lower():return '请核对网络；请求结果可能未知，请先查看用量与恢复提示。'
    return '可核对接口地址、密钥来源、模型与网络；当前证据无法确定具体原因。'
