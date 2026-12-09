from gui.appearance import help_text
"""Task pages using existing configuration, translation and storage services."""
from pathlib import Path

from app.storage import store
from app.config.providers import FREE_ENDPOINT, PROVIDERS, draft_config, provider_label
from app.translation.terms import TERM_CATEGORIES
from gui.theme import COLORS as C
from gui.appearance import EntryCards, panel, text, heading, section, module, placeholder

SOURCE_NAMES = {'official': '本机官方术语', 'community': '社区口语', 'custom': '自定义术语'}


def frame(parent, th):
    return th.tk.Frame(parent, bg=C['bg'])


def fold(parent, app, title, build):
    th = app.th
    body = frame(parent, th)
    opened = [False]
    def toggle():
        opened[0] = not opened[0]
        button.configure(text=('▾ ' if opened[0] else '▸ ') + title)
        if opened[0]:
            body.pack(fill='x', after=button, pady=(8, 12))
            if not body.winfo_children():
                build(body)
        else:
            body.pack_forget()
        app.refresh_layout()
    button = th.button(parent, '▸  ' + title, toggle,kind='disclosure')
    button.configure(anchor='w',padx=4)
    button.pack(fill='x', pady=4)
    return button, body, toggle


def display_feedback(data, *, running, now):
    """Read existing runtime acknowledgements, never infer display from output."""
    if not running:
        return '', ''
    try:
        if not isinstance(data, dict) or not 0 <= now - float(data.get('at', 0)) < 30:
            return '等待当前运行的诊断记录', ''
        def count(key):
            value = data.get(key)
            if value is None:
                return '—'
            if type(value) is not int or value < 0:
                raise ValueError('Invalid runtime count')
            return str(value)
        counts = ('累计：识别确认 ' + count('ocr_confirmed') + ' · 得到译文 ' + count('translated')
                  + ' · 已绘制译文 ' + count('display_translation_drawn'))
        feedback = []
        waiting = count('display_layout_waiting')
        if waiting != '—' and int(waiting) > 0:
            feedback.append(f'{waiting} 条译文暂未显示：显示空间不足；原消息有效时会重新定位')
        from app.presentation.reasons import LABELS
        reasons = data.get('translation_unavailable', {})
        if not isinstance(reasons, dict):
            raise ValueError('Invalid reason counts')
        for code, value in reasons.items():
            if type(value) is not int or value < 0:
                raise ValueError('Invalid reason count')
            if value:
                label = '未配置密钥（翻译接口）' if code == 'none' else LABELS.get(code, '翻译未完成')
                feedback.append(f'{label} ×{value}')
        status = data.get('ui_status')
        if data.get('review_record_error'):
            feedback.append('审核记录保存失败，已暂停新 API；可以重试保存')
        if isinstance(status, str) and status and status != '译文未显示：显示空间不足':
            feedback.append(status)
        evidence = data.get('recognition_evidence')
        if isinstance(evidence, dict) and evidence.get('last_failure'):
            feedback.append('识别诊断截图保存失败；本次反馈可能缺少画面，请手动选择截图补充')
        return counts, '\n'.join(feedback)
    except (TypeError, ValueError, OverflowError):
        return '诊断记录异常，无法核对显示结果', ''


def build_translation(parent, app):
    from gui import pages as p
    import time
    th=app.th
    heading(parent,th,'接收翻译',compact=True)
    hero=module(parent,th,'运行状态')
    inner=panel(hero,th);inner.pack(fill='both')
    status=th.label(inner,'',fg=C['fg'],font=th.font_heading);status.pack(anchor='w')
    th.hairline(inner,pady=(8,10))
    note=text(inner,th,'',small=True,muted=True,wraplength=820,justify='left');note.pack(anchor='w',pady=(5,0))
    diagnostic = {}
    def build_diagnostics(body):
        app.display_counts=text(body,th,'',small=True,muted=True,wraplength=700,justify='left')
        app.display_counts.pack(anchor='w',pady=(5,0))
        app.display_feedback=text(body,th,'',small=True,muted=True,wraplength=700,justify='left')
        app.display_feedback.pack(anchor='w',pady=(5,0))
        diagnostic.update(counts=app.display_counts, feedback=app.display_feedback)
        update_diagnostics()
    def update_diagnostics():
        data=store.read_json(store.data_path(app.root_dir,'runtime.json'),None)
        word,_,_=p.status_of(app.root_dir)
        if word not in {'未运行','没有响应'} and isinstance(data,dict) and type(data.get('at')) in (int,float) and 0<=time.time()-data['at']<10:
            input_status=data.get('input_status')
            if isinstance(input_status,str) and input_status:
                note.configure(text=note.cget('text')+'\n游戏剪贴板翻译：'+input_status)
        counts,feedback=display_feedback(data,running=word!='未运行',now=time.time())
        if diagnostic:
            diagnostic['counts'].configure(text=counts)
            diagnostic['feedback'].configure(text=feedback)
    def retry_review():
        from app.runtime.panel_instance import request_exit
        if request_exit(app.root_dir,action='retry_review'):
            app.set_status('已提交重新保存请求，等待实际结果',C['muted'])
        else:app.set_status('未能提交重试，请重新打开面板或导出诊断',C['err'])
    retry_button=th.button(inner,'重试保存审核记录',retry_review)
    from gui.interactions import help_for
    help_for(retry_button,'重新尝试保存待处理的审核记录。保存成功后才能继续新 API 请求；操作结果会在运行状态中反馈。')
    runbar=panel(inner,th);runbar.pack(anchor='w',pady=(8,0))
    starting=[None,0.]
    def run_action():
        from app.runtime.panel_instance import request_exit
        word,why,color=p.status_of(app.root_dir)
        if word!='未运行':
            action='resume' if word=='已暂停' else 'pause'
            sent=request_exit(app.root_dir,action=action)
            app.set_status('已提交操作，等待运行状态确认' if sent else '操作未提交；未确认当前后台，请重试',C['muted'] if sent else C['err'])
            return
        try:
            import subprocess,sys
            script=Path(app.root_dir)/'scripts/run.py'
            if not getattr(sys,'frozen',False) and not script.is_file():raise OSError('当前目录缺少启动程序')
            command=[sys.executable,'--no-panel'] if getattr(sys,'frozen',False) else [sys.executable,'-X','utf8',str(script),'--no-panel']
            starting[:]=[subprocess.Popen(command,cwd=app.root_dir,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)),time.monotonic()]
            run_button.configure(state='disabled')
            app.set_status('已请求启动，等待后台心跳确认',C['muted'])
        except OSError as exc:app.set_status('启动失败：'+str(exc),C['err'])
    run_button=th.button(runbar,'启动',run_action,kind='primary');run_button.configure(width=9);run_button.pack(side='left')
    help_for(run_button,lambda: {'启动':'启动后台助手，等待心跳确认后开始工作。',
        '暂停':'暂停接收识别；可点击恢复继续。', '恢复':'恢复接收识别，游戏在前台时继续扫描聊天。'}.get(run_button.cget('text'),''))
    for label, page in (('测试识别','recognition'),('配置接口','api'),('诊断与反馈','settings')):
        button=th.button(runbar,label,lambda page=page:app.open_page(page))
        help_for(button,{'recognition':'打开识别与显示，检查识别范围并使用测试功能。',
            'api':'打开翻译接口，配置并检查联网翻译。',
            'settings':'打开设置中的反馈与排查，可查看最近问题并导出脱敏诊断包。'}[page])
        button.pack(side='left',padx=(8,0))
    app.run_controls=dict(button=run_button,action=run_action)
    from gui.receive_messages import ReceiveMessages
    app.receive_messages = ReceiveMessages(parent, app)
    receive_options=section(parent,th,'接收选项')
    _,controls=p._row(receive_options,th,'联网翻译',app=app)
    config=p._load_config(app.root_dir)
    p._switch(app,controls,'translate_api',config)
    from gui.game_settings import language_control
    language_control(receive_options,app,'receive_target','收到的消息译成（重启后生效）',config)
    button,body,toggle=fold(receive_options, app, '诊断详情', build_diagnostics)
    app.diagnostic_controls=dict(button=button,body=body,toggle=toggle)
    def tick():
        word,why,color=p.status_of(app.root_dir)
        status.configure(text='运行中' if word=='正在运行' else word,fg=color)
        note.configure(text=current_problem(data=store.read_json(store.data_path(app.root_dir,'runtime.json'),None),
            config=p._load_config(app.root_dir),word=word,why=why,now=time.time()))
        action_text='启动' if word=='未运行' else '恢复' if word=='已暂停' else '暂停'
        if run_button.cget('text') != action_text:
            run_button.configure(text=action_text)
        if starting[0] is not None:
            if word!='未运行':
                starting[0]=None;run_button.configure(state='normal');app.set_status('后台已启动',C['ok'])
            elif starting[0].poll() is not None or time.monotonic()-starting[1]>15:
                starting[0]=None;run_button.configure(state='normal');app.set_status('启动未获确认，请查看诊断记录',C['err'])
        data=store.read_json(store.data_path(app.root_dir,'runtime.json'),None)
        if (word not in {'未运行','没有响应'} and isinstance(data,dict)
                and type(data.get('at')) in (int,float) and 0<=time.time()-data['at']<10):
            notice=p._ocr_backend_notice(data)
            if notice and word != '兼容识别':
                note.configure(text=note.cget('text')+'；'+notice)
        if (word not in {'未运行','没有响应'} and isinstance(data,dict) and data.get('review_record_error')
            and type(data.get('at')) in (int,float) and 0<=time.time()-data['at']<10):
            retry_button.pack(anchor='w',pady=(8,0))
        else:retry_button.pack_forget()
        update_diagnostics()
        app.after_page(1500,tick)
    tick()


def current_problem(*, data, config, word, why, now):
    if word in {'未运行','没有响应','已暂停'}:
        return why
    if not isinstance(data,dict) or type(data.get('at')) not in (int,float) or not 0<=now-data['at']<30:
        return '等待当前诊断记录'
    if data.get('review_record_error'):
        return '审核记录保存失败，已暂停新 API'
    if config.get('translate_api') and config.get('endpoint') != FREE_ENDPOINT and not config.get('api_key'):
        return '未配置密钥（翻译接口）'
    value=data.get('ui_status')
    return value if isinstance(value,str) and value else why


def build_sending(parent,app):
    from gui.game_settings import build_language_settings
    heading(parent,app.th,'发言翻译')
    area=section(parent,app.th,'游戏内发言')
    build_language_settings(area,app)


def build_api_settings(parent, app):
    from gui import pages as p
    from gui.secret_entry import bind_secret_entry
    th = app.th
    heading(parent,th,'翻译接口')
    parent=section(parent,th,'接口配置')
    config=p._load_config(app.root_dir)
    draft=getattr(app,'_api_draft',None)
    if draft is None:
        draft=app._api_draft=dict(provider=config.get('provider','deepseek'), model=config['model'],
            endpoint=config['endpoint'],key='',dirty=False)
    provider = th.tk.StringVar(value=provider_label(draft))
    from gui.api_help import build_help, configuration_summary
    help_state=text(parent,th,configuration_summary(config),small=True,muted=True,justify='left')
    help_state.pack(fill='x',pady=(0,12))
    help_state.bind('<Configure>',lambda e:help_state.configure(wraplength=max(180,e.width-8)))
    def field_row(label,hint=''):
        row,holder=p._row(parent,th,label,hint,app)
        holder.configure(width=400,height=44);holder.pack_propagate(False)
        def fit(e):
            holder.configure(width=max(round(220*th.ui_scale),min(round(420*th.ui_scale),int(e.width*.48))),
                             height=max(round(44*th.ui_scale),th.font.metrics('linespace')+16))
            holder.grid_configure(padx=(0,max(0,int(e.width*.12)-20)))
        row.bind('<Configure>',fit,add='+')
        th.hairline(parent,pady=(0,2))
        return holder
    provider_field=field_row('服务商','预设会填入对应的模型与接口地址；保存后才会应用。')
    provider_box=th.combobox(provider_field,textvariable=provider,values=tuple(PROVIDERS.values()),state='readonly',font=th.font)
    provider_box.pack(fill='both',expand=True)
    model_field=field_row('模型','可选择预设或填写服务商支持的完整模型名称。')
    model=th.tk.StringVar(value=draft['model'])
    box=th.combobox(model_field,textvariable=model,state='normal',font=th.font)
    box.pack(fill='both',expand=True)
    key_field=field_row('API Key','留空不修改已保存的密钥；保存不联网。')
    key=th.tk.StringVar(value=draft['key'])
    border,entry=th.entry(key_field,key,show='•');border.pack(fill='both',expand=True)
    hint=text(parent,th,'',small=True,muted=True);hint.pack(anchor='e',pady=(2,8))
    bind_secret_entry(entry,key,lambda value:p._save('api_key',value,app),source=config.key_source,hint=hint,
                      invalid=lambda:app.set_status('保存失败：不能保存掩码',C['err']),autosave=False)
    build_help(parent,app,config,provider,state=help_state)
    advanced=panel(parent,th)
    advanced_open=[provider.get()==PROVIDERS['custom']]
    def toggle_advanced():
        advanced_open[0]=not advanced_open[0]
        show_advanced()
    advanced_button=th.button(parent,'▸  高级设置',toggle_advanced,kind='disclosure')
    advanced_button.configure(anchor='w',padx=4)
    advanced_button.pack(fill='x',pady=(4,6))
    syncing=[False]
    def show_advanced():
        opened=advanced_open[0] or provider.get()==PROVIDERS['custom']
        advanced_button.configure(text='▾  高级设置' if opened else '▸  高级设置')
        if opened:advanced.pack(fill='x',after=advanced_button)
        else:advanced.pack_forget()
    text(advanced,th,'接口地址 · 完整 chat/completions 地址',small=True,muted=True).pack(anchor='w',pady=(0,6))
    endpoint=th.tk.StringVar(value=draft['endpoint'])
    endpoint_border,endpoint_entry=th.entry(advanced,endpoint)
    endpoint_border.pack(fill='x')
    show_advanced()
    from gui.api_help import bind_presets
    select_provider, refresh_preset = bind_presets(provider_box, provider, box, model, entry, key,
                                                  endpoint_entry, endpoint, hint)
    provider_box.bind('<<ComboboxSelected>>',lambda _event:show_advanced(),add='+')
    def save():
        from gui.api_save import persist_api_draft
        value = key.get().strip()
        provider_key = next(k for k,v in PROVIDERS.items() if v == provider.get())
        ok, _why = persist_api_draft(app, provider_key=provider_key, model=model.get(),
                                     endpoint=endpoint.get(), key=value)
        if not ok:
            return
        patch = dict(model=model.get().strip(), endpoint=endpoint.get().strip(), provider=provider_key)
        key.set('')
        draft['dirty']=False
        dirty.configure(text='已保存',fg=C['ok'])
        latest = p._load_config(app.root_dir)
        refresh_preset()
        help_state.configure(text=configuration_summary(latest))
        if latest.key_source == 'environment':
            app.watch_application_fields({k:v for k,v in patch.items() if k!='provider'}, prefix='运行密钥仍由环境变量优先提供；接口')
        else:
            app.watch_application_fields({k:v for k,v in patch.items() if k!='provider'} | ({'api_key':value} if value else {}))
    savebar=panel(parent,th);savebar.pack(fill='x',pady=(17,23))
    actions=panel(savebar,th);actions.pack(fill='x')
    th.button(actions,'保存',save,kind='primary').pack(side='left')
    dirty=text(actions,th,'未保存' if draft['dirty'] else '',small=True,muted=True)
    dirty.pack(side='right')
    def changed(*_):
        if syncing[0]:return
        draft.update(model=model.get(),endpoint=endpoint.get(),key=key.get(),
            provider=next(k for k,v in PROVIDERS.items() if v==provider.get()),dirty=True)
        app._api_revision=getattr(app,'_api_revision',0)+1
        app._application_generation+=1
        dirty.configure(text='未保存',fg=C['warn'])
        app.set_status('未保存',C['warn'],page='api')
        invalidate_test()
    for variable in (provider,model,key,endpoint):variable.trace_add('write',changed)
    from gui.game_settings import connection_button
    invalidate_test = connection_button(actions,app,lambda:draft_config(p._load_config(app.root_dir), endpoint.get(),
        model.get(), key.get()),status_parent=savebar)
    feedback=text(savebar,th,'',small=True,muted=True,wraplength=700,justify='left');feedback.pack(anchor='w',fill='x',pady=(6,0))
    feedback.bind('<Configure>',lambda event:feedback.configure(wraplength=max(180,event.width-12)))
    app._page_feedback=feedback
    app.api_controls=dict(key=key,entry=entry,model=model,box=box,save=save,hint=hint,
                          endpoint=endpoint,provider=provider,select_provider=select_provider,dirty=dirty)
    def sync_api():
        latest=p._load_config(app.root_dir)
        if not draft['dirty']:
            draft.update(provider=latest.get('provider','deepseek'),model=latest['model'],
                         endpoint=latest['endpoint'],key='')
        syncing[0]=True
        try:
            provider.set(provider_label(draft))
            model.set(draft['model']);endpoint.set(draft['endpoint']);key.set(draft['key'])
        finally:
            syncing[0]=False
        dirty.configure(text='未保存' if draft['dirty'] else '')
        refresh_preset()
        show_advanced()
        help_state.configure(text=configuration_summary(latest))
    app.api_controls['sync']=sync_api
    app.api_controls['refresh_summary']=lambda:help_state.configure(text=configuration_summary(p._load_config(app.root_dir)))
    # Existing budgets stay effective; no price guesses and no silent reset.
    if config.get('budget_session') or config.get('budget_daily'):
        area=section(parent,th,'已有费用保护')
        text(area,th,'已设置金额上限；费用依据不足时会暂停 API，本地翻译继续。',small=True,muted=True,wraplength=820).pack(anchor='w')
        def release():
            from tkinter import messagebox
            if not messagebox.askyesno('处理已有费用保护','是否解除已有金额上限？\n之后 API 仍可能产生费用，需要重新启动助手后生效。',parent=app.root):return
            repo=p._config_repository(app.root_dir)
            if repo.save({'budget_session':0.0,'budget_daily':0.0}):
                latest=repo.load()
                if latest['budget_session']==latest['budget_daily']==0:app.set_status('已保存解除限制，重新启动助手后生效',C['warn']);return
            app.set_status('解除限制保存失败；原有保护保留',C['err'])
        th.button(area,'处理费用保护',release).pack(anchor='w',pady=8)


def build_preferences(parent, app):
    from gui import pages as p
    th=app.th
    config=p._load_config(app.root_dir)
    preferences=section(parent,th,'个人偏好')
    import app.platform.launcher as launcher
    row,holder=p._row(preferences,th,'游戏启动时启动助手')
    if launcher.autostart_supported():
        var=th.tk.BooleanVar(value=launcher.is_autostart_enabled(app.root_dir))
        def start():
            ok,why=launcher.set_autostart(var.get(),app.root_dir)
            var.set(launcher.is_autostart_enabled(app.root_dir));app.set_status(why,C['ok'] if ok else C['err'])
        app.startup_control=th.ttk.Checkbutton(holder,variable=var,command=start,style='GoldSwitch.TCheckbutton')
        app.startup_control.pack()
    else:text(holder,th,'当前系统不支持',small=True,muted=True).pack()
    help_text(preferences,th,'默认关闭。开启后立即监听，登录 Windows 后继续监听；大厅阶段自动在后台运行助手，并提示“锁语已开启”，退出游戏后保存记录并退出助手。可右键托盘图标打开主面板。',
              small=True,muted=True,wraplength=820,justify='left').pack(anchor='w')
    row,holder=p._row(preferences,th,'关闭窗口时')
    labels={'exit':'退出助手','tray':'收起到托盘'}
    action=th.tk.StringVar(value=labels[config.get('close_action','exit')])
    chooser=th.combobox(holder,textvariable=action,values=tuple(labels.values()),state='readonly',width=14,font=th.font)
    chooser.pack()
    def choose(_event=None):
        value=next(key for key,label in labels.items() if label==action.get())
        if p._save('close_action',value,app):app.set_status('已保存，关闭窗口时使用此选择',C['ok'])
        else:action.set(labels[p._load_config(app.root_dir).get('close_action','exit')])
    chooser.bind('<<ComboboxSelected>>',choose)
    app.close_controls=dict(variable=action,box=chooser,save=choose)
    def refresh():
        current=p._load_config(app.root_dir)
        action.set(labels[current.get('close_action','exit')])
        if launcher.autostart_supported():
            var.set(launcher.is_autostart_enabled(app.root_dir))
    app.refresh_preferences=refresh
    area=section(parent,th,'首次设置')
    help_text(area,th,'重新打开安装后的接口填写引导；不会清空已有配置，也不会自动启用联网翻译。',
         small=True,muted=True,wraplength=820,justify='left').pack(anchor='w')
    th.button(area,'重新运行首次设置',lambda:app.open_page('onboarding')).pack(anchor='w',pady=8)
    from gui.feedback import build
    build(parent,app)


def build_recognition_settings(parent, app):
    from gui import pages as p
    from gui.game_settings import build_recognition, build_region_tools
    th=app.th
    heading(parent,th,'识别与显示')
    config=p._load_config(app.root_dir)
    region=section(parent,th,'识别范围')
    build_recognition(region,app)
    p._render_spec(app,region,('experimental_multilingual',),config)
    text(region,th,'默认识别英语、俄语、日语、韩语等语言；可关闭多语言以仅识别英语。修改后重启助手生效。',
         small=True,muted=True,wraplength=720).pack(anchor='w',pady=(0,8))
    app.game_settings, app.region_test = build_region_tools(region,app)
    display=section(parent,th,'译文显示')
    controls=p._render_spec(app,display,('font_size',),config)
    from gui.display_preview import DisplayPreview
    app.display_preview=DisplayPreview(display,th,controls['font_size'])
    app.display_preview.pack(fill='x',pady=(16,0))
    try:
        import app.recognition.ocr as ocr
        if not ocr.find_tesseract(config.get('tesseract','')):
            area=section(parent,th,'OCR 需要修复')
            text(area,th,'未找到 Tesseract，请选择已安装的程序文件。',small=True,muted=True).pack(anchor='w')
            p._render_spec(app,area,('tesseract',),config)
    except ImportError:
        text(parent,th,'识别组件不可用，请修复安装后重新打开助手。',small=True,muted=True).pack(anchor='w')


def build_settings(parent, app):
    heading(parent,app.th,'设置')
    app.updater.build(parent)
    app.maintenance.build(parent)
    from gui.game_resources import build
    build(parent, app, inspect=False)
    build_preferences(parent,app)
    app.updater.build_uninstall(parent)


class Dictionary:
    def __init__(self, parent, app):
        self.app, self.th, self.parent = app, app.th, parent
        self.resources = app.game_resources
        self.resources.inspect()
        self.resource_state = None
        self.state = getattr(app, '_dictionary_state', None) or dict(selected=None)
        app._dictionary_state = self.state
        self.rows = []
        self.selected = None
        self.editing = False

        th = self.th
        parent = module(parent, th, '词库')
        head = heading(parent, th, '游戏术语')
        text(head, th, '按类别查找官方名称、玩家叫法和自定义术语。', small=True, muted=True).pack(
            anchor='w', pady=(5, 3))
        self.resource_status = text(head, th, '', small=True, muted=True, wraplength=700, justify='left')
        self.resource_status.pack(fill='x', pady=(0, 10))
        self.resource_status.bind('<Configure>',
            lambda event: self.resource_status.configure(wraplength=max(180, event.width)))
        actions = panel(parent, th)
        actions.pack(fill='x')
        self.add_button = th.button(actions, '＋ 新增术语', self.edit_term, kind='primary')
        self.add_button.pack(side='left')
        fold(parent, app, '匹配预览', self.build_match_preview)
        th.hairline(parent, pady=(0, 16))
        grid = panel(parent, th)
        grid.pack(fill='both', expand=True)
        grid.columnconfigure(0, weight=11, uniform='dictionary')
        grid.columnconfigure(1, weight=9, uniform='dictionary')
        left = panel(grid, th)
        left.grid(row=0, column=0, sticky='nsew', padx=(0, 22))
        details = panel(grid, th)
        details.grid(row=0, column=1, sticky='new')
        left._hover_module = details._hover_module = True
        self.editor_title = th.label(details, '条目详情', font=th.display_font(11))
        self.editor_title.pack(anchor='w', padx=16, pady=10)
        th.hairline(details)
        self.editor = panel(details, th, padx=16, pady=8)
        self.editor.pack(fill='both', expand=True)

        self.keyword = th.tk.StringVar()
        filters = panel(left, th)
        filters.pack(fill='x', pady=(0, 8))
        text(filters, th, '分类', small=True).pack(side='left', padx=(0, 8))
        self.category = th.tk.StringVar(value='全部分类')
        self.category_filter = th.ttk.Combobox(filters, textvariable=self.category, width=13,
                                               values=('全部分类', *TERM_CATEGORIES), state='readonly')
        self.category_filter.pack(side='left')
        self.category_filter.bind('<<ComboboxSelected>>', self.refresh)
        border, search = th.entry(left, self.keyword, width=20)
        border.pack(fill='x', pady=(0, 12))
        self.search = search
        search.configure(disabledbackground=C['soft'], disabledforeground=C['muted'])
        search.bind('<KeyRelease>', self.refresh)
        placeholder(search, self.keyword, th, '搜索英文名、中文名或别名')
        self.list = EntryCards(left, th, self.select)
        self.count = text(left, th, '', small=True, muted=True)
        self.count.pack(anchor='w', pady=(10, 0))

        def fit(_event=None):
            self.list.set_height(app.canvas.winfo_height() - 445)

        fit_id = app.canvas.bind('<Configure>', fit, add='+')
        self.list.frame.bind('<Destroy>',
            lambda event: app.canvas.unbind('<Configure>', fit_id) if event.widget is self.list.frame else None)
        fit()
        app._refresh_dictionary = self.refresh
        self.resources_changed()

    def resources_changed(self):
        state = (self.resources.revision, self.resources.message)
        if state != self.resource_state:
            self.resource_state = state
            self.refresh()

    def refresh(self, _event=None):
        from app.translation.custom_terms import read_custom_terms
        from app.translation.terms import glossary_reference_groups

        self.custom = read_custom_terms(self.app.root_dir)
        rows = list(glossary_reference_groups(self.resources.records, custom=self.custom))
        self.term_rows = {row['key']: row for row in rows}
        if self.resources.records:
            status = f'已载入 {len(self.resources.records)} 条本机官方术语。'
        elif self.resources.busy:
            status = '本机官方术语校验中。'
        else:
            status = '未载入本机官方术语，可在「设置 → 游戏资料」准备。'
        self.resource_status.configure(text=status)
        keyword = self.keyword.get().strip().casefold()
        category = self.category.get()
        self.rows = [row for row in rows if (category == '全部分类' or row['cat'] == category)
                     and (not keyword or keyword in ' '.join(
                         str(row.get(key, '')) for key in ('original', 'translation', 'aliases')).casefold())]
        for row in self.rows:
            row['source_label'] = ('已修改' if row['source'] == 'custom' and self.has_reference(row)
                                   else SOURCE_NAMES[row['source']])
        key = self.state['selected']
        self.list.set_rows(self.rows, key, 'reference')
        self.list.title.configure(text=category if category != '全部分类' else '按类别排列')
        self.count.configure(text=f'显示 {len(self.rows)} / 共 {len(rows)} 条')
        if not self.editing:
            self.select(key)

    def has_reference(self, row):
        return bool(row['official_name'] or self.custom.get(row['key'], {}).get('reference'))

    def clear_editor(self, title):
        self.editor_title.configure(text=title)
        for child in self.editor.winfo_children():
            child.destroy()

    def select(self, key):
        if self.editing:
            self.list.set_rows(self.rows, self.state['selected'], 'reference')
            self.edit_note.configure(text='请先保存或取消当前修改。', fg=C['warn'])
            return
        row = next((row for row in self.rows if row['key'] == key), None)
        self.state['selected'] = row['key'] if row else None
        if row == self.selected and self.editor.winfo_children():
            return
        self.selected = row
        self.clear_editor('条目详情')
        th = self.th
        if row is None:
            text(self.editor, th, '从左侧选择术语查看或修改。', small=True, muted=True).pack(
                anchor='w', pady=(8, 4))
            text(self.editor, th, '要添加新词，请点击「新增术语」。', small=True, muted=True).pack(anchor='w')
            return
        actions = panel(self.editor, th)
        actions.pack(fill='x', pady=(0, 12))
        th.button(actions, '编辑术语', lambda: self.edit_term(row)).pack(side='left')
        if row['source'] == 'custom':
            reference = self.has_reference(row)
            label = '恢复默认' if reference else '删除术语'
            th.link(actions, label, lambda: self.remove_term(row),
                    fg=None if reference else C['err']).pack(side='left', padx=(8, 0))
        text(self.editor, th, '英文名', small=True, muted=True).pack(anchor='w')
        th.label(self.editor, row['original'], font=th.font, justify='left', wraplength=360).pack(
            fill='x', padx=12, pady=6)
        text(self.editor, th, row['source_label'], small=True, muted=True).pack(anchor='w', pady=(0, 4))
        if row.get('aliases') and row['source'] != 'community':
            aliases = text(self.editor, th, '别名  ' + '、'.join(row['aliases']), small=True, muted=True,
                           wraplength=340, justify='left')
            aliases.pack(fill='x', pady=(0, 6))
            aliases.bind('<Configure>', lambda event: aliases.configure(wraplength=max(120, event.width - 4)))
        label = '常见叫法' if row['source'] == 'community' else '中文名'
        text(self.editor, th, label, small=True, muted=True).pack(anchor='w', pady=(0, 6))
        self.draft = th.tk.Text(self.editor, height=3, width=20, font=th.font, wrap='word',
                                bg=C['soft'], fg=C['fg'], relief='flat', padx=10, pady=8)
        self.draft.insert('1.0', row['translation'])
        self.draft.configure(state='disabled')
        self.draft.pack(fill='x', pady=(0, 10))

    def edit_term(self, row=None):
        import re
        from app.translation.custom_terms import save_custom_term

        self.editing = True
        self.add_button.configure(state='disabled')
        self.search.configure(state='disabled')
        self.clear_editor('编辑术语' if row else '新增术语')
        th = self.th
        body = self.editor
        actions = panel(body, th)
        actions.pack(fill='x', pady=(0, 10))
        reference = row is not None and self.has_reference(row)
        current = self.custom.get(row['key'], {}) if row else {}
        english = th.tk.StringVar(body, value=row['original'] if row else '')
        chinese = th.tk.StringVar(body, value=row['translation'] if row and row['source'] != 'community' else '')
        aliases = th.tk.StringVar(body, value='，'.join(current.get('aliases', ())))
        fields = []
        for label, value in (('英文名（必填）', english), ('中文名（必填）', chinese), ('别名（选填）', aliases)):
            text(body, th, label, small=True).pack(anchor='w', pady=(0, 4))
            border, entry = th.entry(body, value, width=23)
            border.pack(fill='x', pady=(0, 9))
            fields.append(entry)
        hint = '多个别名用逗号分隔，例如「老七，放电哥」。'
        if reference:
            hint += '原有叫法仍可匹配。'
        help_label = text(body, th, hint, small=True, muted=True, wraplength=295, justify='left')
        self.edit_note = text(body, th, '', small=True, wraplength=295, justify='left')
        for label in (help_label, self.edit_note):
            label.pack(fill='x', pady=(0, 6))
            label.bind('<Configure>', lambda event: event.widget.configure(wraplength=max(120, event.width - 4)))

        def save(_event=None):
            name = english.get().strip()
            for value, message, field in ((name, '请填写英文名。', fields[0]),
                                           (chinese.get().strip(), '请填写中文名。', fields[1])):
                if not value:
                    self.edit_note.configure(text=message, fg=C['err'])
                    field.focus_set()
                    return 'break'
            key = row['key'] if row else None
            lookup = name.casefold()
            if any(item['key'] != key and lookup in {item['key'], item['original'].casefold()}
                   for item in self.term_rows.values()):
                self.edit_note.configure(text='同名术语已存在，请取消后搜索该词条并编辑。', fg=C['err'])
                fields[0].focus_set()
                return 'break'
            try:
                names = [alias.strip() for alias in re.split(r'[,，、]', aliases.get()) if alias.strip()]
                key = save_custom_term(self.app.root_dir, key, name, chinese.get(), names, reference=reference)
            except (OSError, ValueError, TimeoutError) as exc:
                self.edit_note.configure(text=str(exc), fg=C['err'])
                return 'break'
            self.finish_edit(key)
            self.app.set_status('术语已保存，后续 AI 翻译可使用。', C['ok'], page='dictionary')
            return 'break'

        th.button(actions, '保存术语', save, kind='primary').pack(side='left')
        th.link(actions, '取消', lambda: self.finish_edit(self.state['selected'])).pack(
            side='left', padx=(8, 0))
        for entry in fields:
            entry.bind('<Return>', save)
            entry.bind('<Escape>', lambda _event: self.finish_edit(self.state['selected']))
        self.app.refresh_layout()
        self.app.workspace.reveal(self.editor_title)
        fields[0].focus_set()

    def finish_edit(self, key):
        self.editing = False
        self.add_button.configure(state='normal')
        self.search.configure(state='normal')
        self.clear_editor('条目详情')
        self.refresh_selection(key)
        self.app.refresh_layout()

    def refresh_selection(self, key):
        self.state['selected'] = key
        self.refresh()
        if key not in self.term_rows:
            return
        if self.selected is None:
            self.keyword.set('')
            self.category.set('全部分类')
            self.state['selected'] = key
            self.refresh()
        self.list.reveal(key)

    def remove_term(self, row):
        from tkinter import messagebox
        from app.translation.custom_terms import remove_custom_term

        reference = self.has_reference(row)
        action = '恢复默认' if reference else '删除术语'
        name = row['original']
        question = (f'将「{name}」恢复默认？\n你修改的名称和别名会被移除。' if reference else
                    f'删除「{name}」？\n这条术语和别名将从自定义词库中移除。')
        if not messagebox.askyesno(action, question,
                                   icon='warning', default='no', parent=self.app.root):
            return
        key = row['key']
        try:
            remove_custom_term(self.app.root_dir, key)
        except (OSError, ValueError, TimeoutError) as exc:
            self.app.set_status(str(exc), C['err'], page='dictionary')
            return
        self.refresh_selection(key if reference else None)
        self.app.set_status('已恢复默认术语。' if reference else '已删除自定义术语。', C['ok'], page='dictionary')

    def build_match_preview(self, parent):
        from gui import pages as p

        th = self.th
        settings = panel(parent, th)
        settings.pack(fill='x', pady=(0, 8))
        text(settings, th, '使用术语与离线短语', small=True).pack(side='left', padx=(0, 8))
        self.builtins = p._switch(self.app, settings, 'builtins_enabled', p._load_config(self.app.root_dir))
        query = th.tk.StringVar()
        result = text(parent, th, '', small=True, muted=True, justify='left', wraplength=680)
        actions = panel(parent, th)
        actions.pack(fill='x')
        border, entry = th.entry(actions, query, width=35)
        border.pack(side='left', fill='x', expand=True)
        def preview(_event=None):
            from app.translation.custom_terms import read_custom_terms
            from app.translation.terms import matching_terms
            value = query.get().strip()
            if not 1 <= len(value) <= 500:
                result.configure(text='请输入 1–500 字查看本地匹配。')
                return
            if not p._load_config(self.app.root_dir)['builtins_enabled']:
                result.configure(text='术语参考已关闭。开启后可查看匹配。')
                return
            pairs = matching_terms(value, official_records=self.resources.records,
                                   custom=read_custom_terms(self.app.root_dir))
            result.configure(text='\n'.join(f'{original} → {term}' for original, term in pairs)
                             if pairs else '没有匹配的游戏术语。')
        th.button(actions, '查看匹配', preview).pack(side='left', padx=(8,0))
        entry.bind('<Return>', preview)
        result.pack(fill='x', pady=(8,0))
        result.bind('<Configure>', lambda e: result.configure(wraplength=max(180,e.width-8)))

def build_dictionary(parent,app):
    app.dictionary=Dictionary(parent,app)
