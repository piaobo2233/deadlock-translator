"""Local feedback report with allowlisted diagnostics and optional editable text."""
import json,os,platform,re,tempfile,time,uuid,zipfile
from datetime import datetime,timezone
from pathlib import Path
from app.config.repository import ConfigRepository
from app.storage import store

MAX_REPORT_BYTES=2*1024*1024
MAX_IMAGE_BYTES=50*1024*1024

def secrets(root):
    raw=store.read_json(store.data_path(root,'config.json'),{})
    file_key=raw.get('api_key','') if isinstance(raw,dict) else ''
    return tuple(value for value in (file_key,os.environ.get('DEEPSEEK_API_KEY','')) if isinstance(value,str) and value)

def clean(text,values=()):
    text=str(text)
    for value in sorted(values,key=len,reverse=True):text=text.replace(value,'[密钥已移除]')
    text=re.sub(r'(?i)\b(?:sk|pk|sess)-[a-z0-9_-]{8,}','[凭据已移除]',text)
    text=re.sub(r'(?i)((?:authorization|bearer|api[_ -]?key|token|secret)["\']?\s*[:=]?\s*["\']?)[^\s,"\'}]+',r'\1[凭据已移除]',text)
    text=re.sub(r'(?i)[a-z]:[\\/]users[\\/][^\\/\s"\']+','[用户目录]',text)
    text=re.sub(r'\b\d{1,3}(?:\.\d{1,3}){3}\b','[地址已移除]',text)
    return text

def tail(path,limit=1024*1024):
    try:
        with open(path,'rb') as f:
            f.seek(0,2);length=f.tell();f.seek(max(0,length-limit));return f.read().decode('utf-8','replace')
    except OSError:return ''

def numeric_fields(value,names):
    return {k:v for k,v in value.items() if k in names and type(v) in (int,float)} if isinstance(value,dict) else {}

def ocr_diagnostics(value):
    # Export fixed numeric fields, never arbitrary OCR text, paths or image data.
    if not isinstance(value,dict):return {}
    result={}
    backend=value.get('backend')
    if isinstance(backend,str) and backend in {'resident','cli','stopped'}:result['backend']=backend
    failure=value.get('last_failure')
    if isinstance(failure,str) and failure:
        result['last_failure']=failure if failure in {
            'OSError','TimeoutError','Empty','RuntimeError','ValueError','BrokenPipeError',
            'FileNotFoundError','PermissionError','TesseractError','TesseractNotFoundError'
        } else 'OtherError'
    result['counts']=numeric_fields(value.get('counts'),{
        'backend_failures','backend_recovered','fallback_resident','fallback_cli',
        'source_verified','source_uncertain','source_disagrees','source_low_confidence',
        'source_empty','native_chinese','source_ocr_timeout','source_ocr_failed',
        'source_no_body','source_image_failed','source_model_missing'})
    stages=value.get('stages')
    result['stages']={name:numeric_fields(stages[name],{'calls','total_ms','mean_ms','max_ms'})
        for name in ('preferred','fallback','source') if isinstance(stages,dict) and name in stages}
    return result


def evidence_diagnostics(value):
    if not isinstance(value, dict):return {}
    result=numeric_fields(value, {'captures_saved','images_saved','events_saved','failures','last_saved_at'})
    failure=value.get('last_failure')
    if isinstance(failure,str) and failure:
        result['last_failure']=failure if failure in {'OSError','PermissionError','ValueError','JSONDecodeError'} else 'OtherError'
    return result

PROBLEM_LIFETIME = 15 * 60
DISPLAY_FAILURES = {
    'layout_unavailable': ('译文已生成，浮层空间不足', '在接收页查看完整译文，或检查游戏窗口和显示区域。'),
    'render_failed': ('译文未能显示', '检查游戏窗口与浮层状态，导出诊断包核对显示阶段。'),
    'expired': ('译文未在原消息有效期内显示', '可导出诊断包核对排队、接口和交付耗时。'),
}
API_FAILURES = {
    401: ('拒绝密钥', '检查密钥与接口是否匹配，保存后可手动测试连接。'),
    403: ('拒绝访问', '检查密钥、账户权限和模型访问权限。'),
    429: ('限流或额度不足', '检查服务额度和速率限制，稍后再试。'),
}


def fresh(at, now, maximum):
    return type(at) in (int, float) and 0 <= now-at <= maximum


def marker_path(root):
    return Path(root) / '.temp' / 'feedback-marker.json'


def read_mark(root, *, now):
    value = store.read_json(marker_path(root), {})
    at = value.get('at') if isinstance(value, dict) else None
    return at if fresh(at, now, 86400) else None


def mark_problem(root):
    path = marker_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    at = int(time.time())
    if not store.atomic_write_json(path, {'at': at}):
        raise OSError('问题时间未能保存')
    return at


def recent_problem(runtime, diagnosis, sessions, *, now):
    from app.config.providers import PROVIDERS

    runtime = runtime if isinstance(runtime, dict) else {}
    candidates = []

    def remember(at, stage, title, next_step, *, code=None, action=None):
        if fresh(at, now, PROBLEM_LIFETIME):
            row = dict(at=at, stage=stage, title=title, next_step=next_step)
            if code is not None:
                row['http_status'] = code
            if action:
                row['action'] = action
            candidates.append(row)

    def api_issue(row, name, qualifier):
        code = row.get('http_status')
        message, next_step = API_FAILURES.get(code, (
            '未得到可用响应', '检查联网开关、网络和接口配置。导出日志时不会重新请求。'))
        provider = PROVIDERS.get(name, '翻译接口') if isinstance(name, str) else '翻译接口'
        title = f'{provider} {message}' + (f'（HTTP {code}）' if code is not None else '')
        remember(row.get('at'), qualifier, title, next_step, code=code, action='api')

    tests = [row for session in sessions for row in session['events'] if row.get('code') == 'api-test']
    if tests:
        test = max(tests, key=lambda row: row['at'])
        if test['state'] == 'failed':
            api_issue(test, test.get('provider'), '连接测试')

    runtime_fresh = fresh(runtime.get('at'), now, 10)
    evidence = runtime.get('recognition_evidence')
    recent = evidence.get('recent_api') if runtime_fresh and isinstance(evidence, dict) else None
    events = diagnosis.get('events', [])
    api_events = [row for row in events if row.get('stage') == 'api_return']
    if isinstance(recent, dict) and fresh(recent.get('at'), now, PROBLEM_LIFETIME) and (
            not api_events or recent.get('at', 0) >= api_events[-1].get('at', 0)):
        api_events.append(recent)
    if api_events and api_events[-1].get('successful') is False:
        row = api_events[-1]
        code = row.get('http_status')
        safe_row = dict(row, http_status=code if type(code) is int and 100 <= code <= 599 else None)
        api_issue(safe_row, row.get('provider'), '接收翻译')

    for row in events:
        stage = row['stage']
        if stage == 'ocr' and row.get('reason') == 'no_ocr':
            remember(row.get('at'), 'OCR', '已定位候选框，未读到正文',
                     '开启问题诊断后复现，可附当时截图核对识别范围。', action='recognition')
        elif stage == 'ocr' and row.get('reason') == 'bad_ocr':
            remember(row.get('at'), 'OCR', '检测到文字，识别结果未通过检查',
                     '检查聊天区域是否完整。可附当时截图帮助排查。', action='recognition')
        elif stage == 'admission' and row.get('reason') == 'source_unverified':
            remember(row.get('at'), '正文复核', '识别到文字，正文复核未通过',
                     '核对识别范围和当时画面。', action='recognition')
        elif stage == 'display' and row.get('state') == 'render_failed':
            title, hint = DISPLAY_FAILURES.get(row.get('reason'), DISPLAY_FAILURES['render_failed'])
            remember(row.get('at'), '浮层', title, hint)
        elif stage == 'delivery' and row.get('reason') == 'expired':
            remember(row.get('at'), '交付', *DISPLAY_FAILURES['expired'])
    waiting = runtime.get('display_layout_waiting')
    if runtime_fresh and type(waiting) in (int, float) and waiting > 0:
        at = runtime['at']
        # Current layout is useful; a concrete recorded failure carries more detail.
        if not candidates:
            remember(at, '浮层', *DISPLAY_FAILURES['layout_unavailable'])
    return max(candidates, key=lambda row: row['at'], default={})


def diagnostic_snapshot(root, *, now=None):
    now = time.time() if now is None else now
    cfg = ConfigRepository(store.data_path(root,'config.json'),log=lambda _:None).load()
    runtime = store.read_json(store.data_path(root,'runtime.json'),{})
    summary={'生成时间UTC':datetime.now(timezone.utc).isoformat(),'Python':platform.python_version(),
             '系统':platform.system()+' '+platform.release(),'密钥来源':cfg.key_source,
             '参数':{k:cfg[k] for k in ('model','translate_api','receive_target','send_target','font_size','width','max_messages')},
             '说明':'仅本地生成；文字与截图需使用者主动选择，未包含配置、词库或原始请求库'}
    summary['普通桌面识别参数']={'间隔秒':0.25,'一致帧数':3,'仅游戏前台':True}
    from app.config.providers import provider_label
    summary['服务商'] = provider_label(cfg)
    try:summary['版本']=(Path(root)/'VERSION').read_text(encoding='utf-8-sig').strip()
    except OSError:summary['版本']='未知'
    from app.runtime.diagnostics import history
    summary['近期阶段事件']=history(root, now=now)
    from app.runtime.diagnostic_session import read_report, event_fields
    diagnosis = read_report(root)
    summary['运行模式'] = '问题诊断' if cfg['diagnostic_mode'] else '正常翻译'
    summary['最近问题诊断明细'] = diagnosis
    summary['最近问题'] = recent_problem(runtime, diagnosis, summary['近期阶段事件'], now=now)
    mark = read_mark(root, now=now)
    if mark:
        summary['问题标记时间'] = mark
    summary['诊断保留']='最多 3 个进程会话，每会话 120 条，7 天；文件上限 256 KiB；缺失证据无法判断'
    if isinstance(runtime,dict):
        summary['诊断']={k:v for k,v in runtime.items() if isinstance(k,str) and
            (k in {'at','paused','game','game_foreground','ocr_confirmed','ocr_boxes','translated','display_layout_waiting',
                   'hard_offline','pipeline_errors','queue_pending','queue_display','queue_replaced'} or
             k.startswith(('capture_','recognize_','translate_','display_'))) and type(v) in (int,float,bool)}
        summary['诊断']['recognition_ocr']=ocr_diagnostics(runtime.get('recognition_ocr'))
        from app.runtime.reporting import capture_diagnostics
        summary['诊断']['recognition_capture']=capture_diagnostics(runtime.get('recognition_capture'))
        summary['诊断']['recognition_evidence']=evidence_diagnostics(runtime.get('recognition_evidence'))
        summary['识别计数口径']='按帧、候选框或处理次数累计，各项不可相减推算漏句数；缺少原图时无法确认未检测到的句子。'
        capture = runtime.get('recognition_evidence')
        summary['诊断']['详细日志写入'] = numeric_fields(capture, {'writes', 'failures', 'dropped_events'})
        latest_api = capture.get('recent_api') if isinstance(capture, dict) else None
        if isinstance(latest_api, dict):
            summary['诊断']['最近接口回执'] = event_fields('api_return', **{
                key:value for key,value in latest_api.items() if key != 'stage'})
        summary['诊断']['状态是否实时'] = fresh(runtime.get('at'), now, 10)
        from app.presentation.reasons import LABELS
        summary['诊断']['translation_unavailable']=numeric_fields(runtime.get('translation_unavailable'),LABELS)
    return summary


def log_session(root):
    log = tail(store.data_path(root, 'run.log'))
    position = log.rfind('=== 会话开始')
    if position >= 0:
        log = log[position:]
    start = re.search(r'=== 会话开始 (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)', log)
    try:
        at = datetime.strptime(start[1], '%Y-%m-%d %H:%M:%S').timestamp() if start else None
    except ValueError:
        at = None
    return (log, at) if at is not None else ('', None)


def optional_text(root, session_at=None):
    if session_at is None:
        _, session_at = log_session(root)
    if session_at is None:
        return ''
    lines = []
    # Only text fields; no player names, coordinates, paths or arbitrary JSON.
    for line in tail(store.data_path(root,'chatlog.jsonl'),256*1024).splitlines()[-300:]:
        try:
            row=json.loads(line)
        except ValueError:
            continue
        if isinstance(row,dict) and type(row.get('at')) in (int,float) and row['at'] >= session_at:
            selected={k:row[k] for k in ('at','text','original','translation','translated','out','verdict','reason_code')
                      if k in row and isinstance(row[k],(str,int,float))}
            if selected:
                lines.append(json.dumps(selected,ensure_ascii=False))
    return clean('\n'.join(lines),secrets(root))


def report(root, *, include_text=False, snapshot=None):
    from app.runtime.diagnostic_session import reason_lines

    summary = diagnostic_snapshot(root) if snapshot is None else snapshot
    diagnosis = summary['最近问题诊断明细']
    issue = summary['最近问题']
    times = [datetime.fromtimestamp(diagnosis[key]).strftime('%Y-%m-%d %H:%M:%S')
             for key in ('started_at', 'updated_at') if key in diagnosis]
    lines = ['反馈诊断', issue.get('title', '暂无可定位的近期异常'), issue.get('next_step', ''),
             '最近一段问题诊断', *times, *reason_lines(diagnosis), '',
             json.dumps(summary,ensure_ascii=False,indent=2),'','最近运行的错误与警告分类：']
    log, session_at = log_session(root)
    if session_at is None:
        lines.append('没有可确认的最近会话标记；未附带历史文字。')
    if not summary.get('诊断', {}).get('状态是否实时'):
        lines.append('运行统计已过期，仅供历史排查。')
    classified=[]
    for line in log.splitlines():
        warning = re.match(r'^\s*(\[\d\d:\d\d:\d\d\]\s+)?(\[(?:error|warn)\])\s+(.*)', line)
        if not warning:
            continue
        clock, severity, detail = warning.groups()
        errors = ('OSError','ValueError','RuntimeError','TimeoutError','PermissionError','FileNotFoundError',
                  'JSONDecodeError','BrokenPipeError','TesseractError','TesseractNotFoundError','ConnectionError')
        error = next((name for name in errors if re.search(rf'\b{name}\b',detail)),None)
        classes = [label for label in ('OCR','审核','词库','预算','费用','缓存','请求','保存','采集','渲染')
                   if label in detail]
        classified.append((clock or '') + severity + ' ' + (error or ' / '.join(classes) or '未分类'))
    lines.extend(classified[-200:])
    if len(classified)>200:lines.append('分类记录仅保留最近 200 条；阶段事件单独按会话分组。')
    if include_text:
        lines.extend(['','使用者主动选择附带的文字记录（请预览并删减个人信息）：',
                      optional_text(root, session_at)])
    return clean('\n'.join(lines),secrets(root))


def cleaned_data(value, secret_values):
    if isinstance(value, dict):
        return {key:cleaned_data(item, secret_values) for key, item in value.items()}
    if isinstance(value, list):
        return [cleaned_data(item, secret_values) for item in value]
    return clean(value, secret_values) if isinstance(value, str) else value


def bundle_directory():
    return Path(os.environ.get('LOCALAPPDATA') or Path.home()/'AppData'/'Local')/'LockLingo'/'Feedback'


def export_diagnostics(root, *, attachment='', images=()):
    snapshot = diagnostic_snapshot(root)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    path = bundle_directory()/f'LockLingo-诊断-{stamp}-{uuid.uuid4().hex[:8]}.zip'
    export(root, path, report(root, snapshot=snapshot), images=images,
           snapshot=snapshot, attachment=attachment)
    return path


def export(root,path,content,*,images=(),snapshot=None,attachment=''):
    if len((str(content)+attachment).encode('utf-8'))>MAX_REPORT_BYTES:raise ValueError('反馈文字超过 2 MiB，请预览并删减')
    if len(images)>5 or sum(Path(p).stat().st_size for p in images)>MAX_IMAGE_BYTES:
        raise ValueError('最多附带 5 张截图，总大小不超过 50 MiB')
    destination=Path(path)
    if destination.suffix.lower()!='.zip':raise ValueError('请选择 ZIP 文件')
    if destination.resolve().is_relative_to(Path(root).resolve()/'data'):
        raise ValueError('请导出到用户选择的反馈目录，不能覆盖程序数据')
    destination.parent.mkdir(parents=True,exist_ok=True)
    temporary=None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent,prefix='.feedback-',suffix='.zip',delete=False) as stream:
            temporary=Path(stream.name)
        with zipfile.ZipFile(temporary,'w',zipfile.ZIP_DEFLATED) as archive:
            hidden = secrets(root)
            archive.writestr('反馈诊断.txt',clean(content,hidden))
            if snapshot is not None:
                safe = cleaned_data(snapshot, hidden)
                sessions = safe.pop('近期阶段事件')
                details = safe.pop('最近问题诊断明细')
                events = [{'session': item['id'], **row} for item in sessions for row in item['events']]
                events.extend(details.pop('events', []))
                latest_api = safe.get('诊断', {}).get('最近接口回执')
                if latest_api and not any(
                        row.get('stage') == 'api_return' and row.get('at') == latest_api.get('at')
                        for row in events):
                    events.append(latest_api)
                for event in events:
                    at = event.get('at')
                    mark = safe.get('问题标记时间')
                    if mark and type(at) in (int, float):
                        event['距问题标记秒'] = round(at - mark, 2)
                events.sort(key=lambda event: event.get('at', 0))
                safe['问题诊断统计'] = details
                archive.writestr('状态.json',json.dumps(safe,ensure_ascii=False,indent=2))
                archive.writestr('阶段事件.jsonl','\n'.join(json.dumps(row,ensure_ascii=False) for row in events))
                archive.writestr('阅读说明.txt',
                    '先看「反馈诊断.txt」的最近问题和处理建议。\n'
                    '「状态.json」列出筛选后的环境和状态，「阶段事件.jsonl」按时间排列。\n'
                    '默认包不含聊天、截图或密钥。勾选的附件单独存放。\n'
                    '缺少诊断事件或绘制回执时，以实际画面为准。\n')
            if attachment.strip():
                archive.writestr('自选文字.txt',clean(attachment,hidden))
            for index,image in enumerate(images,1):
                p=Path(image)
                if p.suffix.lower() not in {'.png','.jpg','.jpeg'} or p.stat().st_size>20*1024*1024:
                    raise ValueError('截图格式不支持或超过 20 MB')
                from PIL import Image
                with Image.open(p) as picture:picture.verify()
                archive.write(p,'用户选择的截图/'+str(index)+p.suffix.lower())
        os.replace(temporary,destination)
    finally:
        if temporary and temporary.exists():temporary.unlink()

def build(parent, app):
    from gui.appearance import panel, section, text
    from gui.theme import COLORS as C
    from tkinter import filedialog
    from app.platform.desktop import _open_path
    from app.runtime.diagnostic_session import read_report
    from app.runtime.diagnostics import history
    from gui import pages
    from gui.workspace import fold

    th = app.th
    body = section(parent, th, '反馈与排查')
    recent = text(body, th, '', wraplength=700, justify='left')
    recent.pack(fill='x', pady=(0, 5))
    next_step = text(body, th, '', small=True, muted=True, wraplength=700, justify='left')
    next_step.pack(fill='x', pady=(0, 5))
    action = th.link(body, '', lambda:None)
    actions = panel(body, th)
    actions.pack(fill='x', pady=(8, 4))
    notice = text(body, th, '默认只导出脱敏诊断。聊天和截图需要主动附带。',
                  small=True, muted=True, wraplength=700, justify='left')
    notice.pack(fill='x', pady=(4, 0))
    for widget in (recent, next_step, notice):
        widget.bind('<Configure>', lambda event, item=widget: item.configure(wraplength=max(180, event.width-8)))

    include_text = th.tk.BooleanVar(value=False)
    images = []
    editor = None
    showing_issue = None
    diagnostic_switch = None

    def refresh():
        nonlocal showing_issue
        now = time.time()
        runtime = store.read_json(store.data_path(app.root_dir, 'runtime.json'), {})
        issue = recent_problem(runtime, read_report(app.root_dir), history(app.root_dir, now=now), now=now)
        if issue != showing_issue:
            showing_issue = issue
            stamp = time.strftime('%H:%M:%S',time.localtime(issue['at'])) if issue else ''
            recent.configure(text=f"{stamp} · {issue['title']}" if issue else '暂无可定位的近期异常')
            next_step.configure(text=issue.get('next_step','问题复现时可标记时间，随后直接导出日志。'))
            route = issue.get('action')
            if route:
                action.configure(text='打开接口配置' if route=='api' else '打开识别设置',
                                 command=lambda destination=route:app.open_page(destination))
                action.pack(before=actions, anchor='w')
            else:
                action.pack_forget()

    def remember():
        try:
            now = mark_problem(app.root_dir)
        except OSError:
            notice.configure(text='问题时间保存失败。仍可导出已有日志。',fg=C['err'])
            return
        stamp = time.strftime('%H:%M:%S',time.localtime(now))
        if not pages._load_config(app.root_dir)['diagnostic_mode']:
            enabled = pages._save('diagnostic_mode', True, app)
            if enabled and diagnostic_switch is not None:
                diagnostic_switch.set(True)
            suffix = '已保存开启诊断。复现后直接导出。' if enabled else '诊断模式未能开启，可导出已有日志。'
        else:
            suffix = '诊断已开启，复现后可直接导出。'
        notice.configure(text=f'已标记问题时间 {stamp} · {suffix}',fg=C['ok'])
        refresh()

    def save():
        attachment = editor.get('1.0','end-1c') if editor is not None and include_text.get() else ''
        try:
            path = export_diagnostics(app.root_dir, attachment=attachment, images=images)
        except (OSError, ValueError, TypeError) as exc:
            message = '导出失败：'+clean(str(exc),secrets(app.root_dir))
            notice.configure(text=message,fg=C['err'])
            app.set_status(message,C['err'])
            return
        opened = _open_path(str(path.parent))
        message = f'已导出 {path.name}' if opened else f'已导出，可在此处找到：{path}'
        notice.configure(text=message,fg=C['ok'])
        app.set_status('诊断包已导出，由你自行发送',C['ok'])

    export_button = th.button(actions, '导出诊断包', save, kind='primary')
    export_button.pack(side='left')
    mark_button = th.button(actions, '记录一次问题', remember)
    mark_button.pack(side='left', padx=(10, 0))

    def evidence(parent):
        nonlocal editor, diagnostic_switch
        from app.config.specification import BY_KEY
        spec = BY_KEY['diagnostic_mode']
        _, holder = pages._row(parent, th, spec['label'], spec['hint'], app)
        diagnostic_switch = pages._switch(app, holder, 'diagnostic_mode', pages._load_config(app.root_dir))
        image_row = panel(parent, th)
        image_row.pack(anchor='w', pady=(6, 0))
        image_status = text(parent, th, '未附带截图', small=True, muted=True)
        image_status.pack(anchor='w')
        editor_container = panel(parent, th)
        editor = th.tk.Text(editor_container,height=6,font=th.font_small,wrap='word')
        editor.pack(fill='x')
        initialized = False

        def show_text():
            nonlocal initialized
            if include_text.get():
                if not initialized:
                    editor.insert('1.0',optional_text(app.root_dir))
                    initialized = True
                editor_container.pack(fill='x',pady=(6,0))
            else:
                editor_container.pack_forget()
            app.refresh_layout()

        th.ttk.Checkbutton(parent,text='附带可删减的文字记录',variable=include_text,command=show_text).pack(anchor='w')

        def attach():
            paths = filedialog.askopenfilenames(parent=app.root,title='选择反馈截图',
                filetypes=[('图片','*.png *.jpg *.jpeg')])
            if paths:
                images[:] = paths
                image_status.configure(text=f'已选择 {len(images)} 张截图，请检查截图上的个人信息。')
                remove.pack(side='left', padx=(10,0))

        def detach():
            images.clear()
            remove.pack_forget()
            image_status.configure(text='未附带截图')

        th.link(image_row,'选择截图',attach).pack(side='left')
        remove = th.link(image_row,'移除截图',detach)

    fold(body, app, '附加证据', evidence)
    app.feedback_controls = dict(export=export_button, mark=mark_button, recent=recent, action=action)
    app._refresh_feedback = refresh
    refresh()

    def poll():
        if app.current == 'settings':
            refresh()
        app.after_page(2500, poll)

    app.after_page(2500, poll)
