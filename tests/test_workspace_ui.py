"""Real Tk controls plus disposable storage transactions; no paid requests."""

import gui.overlay as overlay_ui

import app.platform.desktop as desktop
import app.translation.policy as chat_policy
import gc
import json
import tempfile
import time
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from app.storage import store
from app.config.repository import ConfigRepository
from gui.app import App
import gui.pages


class WorkspaceTests(unittest.TestCase):
    def term_fields(self, dictionary):
        return [widget for border in dictionary.editor.winfo_children() for widget in border.winfo_children()
                if widget.winfo_class() in {'Entry', 'TEntry'}]

    def test_dictionary_adds_edits_and_deletes_game_terms_without_a_phrase_tab(self):
        from app.translation.custom_terms import read_custom_terms
        from app.translation.terms import matching_terms
        from gui.theme import COLORS

        d = self.dictionary()
        self.assertIn('seven', {row['key'] for row in d.rows})
        self.assertNotIn('afk', {row['key'] for row in d.rows})

        self.button('＋ 新增术语').invoke()
        self.app.root.update()
        self.assertEqual(d.editor_title.cget('text'), '新增术语')
        self.assertFalse(any(child.winfo_class() == 'Toplevel' for child in self.app.root.winfo_children()))
        label = next(widget for widget in d.editor.winfo_children()
                     if widget.winfo_class() == 'Label' and widget.cget('text') == '英文名（必填）')
        self.assertEqual(label.cget('bg'), d.editor.cget('bg'))
        self.assertEqual(label.cget('fg'), COLORS['fg'])
        self.assertIn(label.cget('bg'), (COLORS['bg'], COLORS['module_hover']))
        self.assertEqual(d.search.cget('disabledbackground'), COLORS['soft'])
        save = self.button('保存术语')
        self.assertLessEqual(save.winfo_rooty() + save.winfo_height(),
                             self.app.canvas.winfo_rooty() + self.app.canvas.winfo_height())
        self.button('保存术语').invoke()
        self.assertIn('请填写英文名', d.edit_note.cget('text'))

        entries = self.term_fields(d)
        self.assertEqual(len(entries), 3)
        entries[0].insert(0, 'Seven')
        entries[1].insert(0, '柒')
        self.button('保存术语').invoke()
        self.assertIn('同名术语已存在', d.edit_note.cget('text'))
        self.assertFalse(read_custom_terms(self.root))
        for entry, value in zip(entries, ('Glass Cannon', '玻璃火炮', '玻璃炮')):
            entry.delete(0, 'end')
            entry.insert(0, value)
        self.choose(d, 'seven')
        self.assertEqual(entries[0].get(), 'Glass Cannon')
        self.assertTrue(d.editing)
        self.button('保存术语').invoke()
        self.assertEqual(d.selected['key'], 'glass cannon')
        self.assertEqual(d.selected['source'], 'custom')

        self.button('编辑术语').invoke()
        entries = self.term_fields(d)
        entries[0].delete(0, 'end')
        entries[0].insert(0, 'Glass Carbine')
        entries[1].delete(0, 'end')
        entries[1].insert(0, '玻璃大炮')
        self.button('保存术语').invoke()
        custom = read_custom_terms(self.root)
        self.assertNotIn('glass cannon', custom)
        self.assertEqual(custom['glass carbine']['chinese'], '玻璃大炮')
        self.assertIn(('玻璃炮', 'Glass Carbine（玻璃大炮）'),
                      matching_terms('对面有玻璃炮', official_records=[], custom=custom))
        d.keyword.set('玻璃炮')
        d.refresh()
        self.assertEqual([row['key'] for row in d.rows], ['glass carbine'])

        with patch('tkinter.messagebox.askyesno', return_value=False):
            self.button('删除术语').invoke()
        self.assertEqual(read_custom_terms(self.root), custom)
        with patch('tkinter.messagebox.askyesno', return_value=True):
            self.button('删除术语').invoke()
        custom = read_custom_terms(self.root)
        self.assertFalse(matching_terms('对面有玻璃炮', official_records=[], custom=custom))
        self.assertEqual(d.rows, [])
        self.assertFalse(Path(self.glossary).exists())

    def test_dictionary_restores_reference_with_its_inherited_aliases(self):
        from app.translation.custom_terms import read_custom_terms
        from app.translation.terms import matching_terms

        d = self.dictionary()
        self.choose(d, 'seven')
        self.assertEqual(d.selected['source'], 'community')
        self.button('编辑术语').invoke()
        english, chinese, aliases = self.term_fields(d)
        english.delete(0, 'end')
        english.insert(0, 'Seven Test')
        chinese.insert(0, '测试柒')
        aliases.insert(0, '放电哥')
        self.button('取消').invoke()
        self.assertEqual(d.selected['original'], 'Seven')
        self.assertFalse(read_custom_terms(self.root))

        self.button('编辑术语').invoke()
        english, chinese, aliases = self.term_fields(d)
        english.delete(0, 'end')
        english.insert(0, 'Seven Test')
        chinese.insert(0, '测试柒')
        aliases.insert(0, '放电哥')
        self.button('保存术语').invoke()
        custom = read_custom_terms(self.root)
        self.assertTrue(custom['seven']['reference'])
        self.assertEqual(d.selected['source_label'], '已修改')
        self.assertIn(('老七', 'Seven Test（测试柒）'),
                      matching_terms('对面有老七', official_records=[], custom=custom))
        with patch('tkinter.messagebox.askyesno', return_value=True):
            self.button('恢复默认').invoke()
        self.assertEqual(d.selected['original'], 'Seven')
        self.assertEqual(d.selected['source'], 'community')
        self.assertIn('老七', d.selected['aliases'])
        self.assertFalse(read_custom_terms(self.root))

    def test_local_match_preview_uses_custom_terms(self):
        config = store.read_json(self.config)
        config['builtins_enabled'] = True
        store.atomic_write_json(self.config, config)
        from app.translation.custom_terms import save_custom_term
        save_custom_term(self.root, 'seven', 'Seven', '柒', ['放电哥'])
        self.dictionary()
        with self.assertRaises(StopIteration):
            self.button('短语与缩写')
        opener = self.button('▸  匹配预览')
        opener.invoke()
        preview = self.button('查看匹配')
        candidates = list(preview.master.winfo_children())
        entry = None
        while candidates:
            widget = candidates.pop(0)
            if widget.winfo_class() in {'TEntry', 'Entry'}:
                entry = widget
                break
            candidates.extend(widget.winfo_children())
        self.assertIsNotNone(entry)
        entry.insert(0, '放电哥没大')
        with patch('urllib.request.urlopen') as request:
            preview.invoke()
            request.assert_not_called()
        labels = [w.cget('text') for w in preview.master.master.winfo_children()
                  if w.winfo_class() in {'TLabel', 'Label'}]
        self.assertTrue(any('放电哥 → Seven（柒）' in value for value in labels), labels)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.config=store.data_path(self.root,'config.json')
        self.glossary=store.data_path(self.root,'glossary.json')
        self.pending=store.data_path(self.root,'pending.json')
        store.atomic_write_json(self.config,dict(api_key='fixture-key',model='legacy-model',endpoint='https://custom.invalid/v1',builtins_enabled=False,unknown={'keep':1}))
        self.running=patch.object(desktop,'translator_is_running',return_value=False);self.running.start();self.addCleanup(self.running.stop)
        updates = patch('app.platform.updates.fetch_cached', return_value=None)
        updates.start(); self.addCleanup(updates.stop)
        self.app=App(str(self.root),size='1210x850');self.errors=[]
        self.app.root.report_callback_exception=lambda *args:self.errors.append(str(args))
        def close():
            try:self.app.root.destroy()
            except self.app.th.tk.TclError:pass
            self.assertFalse(self.errors)
            self.app=None;gc.collect()
        self.addCleanup(close)

    def seed(self):
        quality=chat_policy._translation_quality_report('help me','帮帮我',{})
        store.atomic_write_json(store.data_path(self.root,'runtime.json'),dict(review_session_id='a'*32))
        from app.storage.requests import fingerprint
        from app.translation.query import QueryKey
        store.save_collection(self.pending,{name:dict(original=name,translation='译文'+name,status=status,source='api',
            quality_checks=quality,request_ids=['request-'+name],
            version_id=fingerprint(dict(query=QueryKey.from_text(name).as_dict(),translation='译文'+name)),
            display_receipt=dict(session_id='a'*32,identity=['a'*32,1,1],request_id='request-'+name,at=1))
            for name,status in (('first','pending'),('second','pending'),('done','accepted'),('ignored','rejected'),('changed','edited'),('archive','archived'))})
        store.save_glossary_file(self.glossary,{'first':store.glossary_entry('已有正式译文')})

    def dictionary(self):
        self.app.open_page('dictionary');self.app.root.update();return self.app.dictionary

    def choose(self,d,key):
        i=next(i for i,r in enumerate(d.rows) if r['key']==key)
        d.list.reveal(key).invoke();self.app.root.update()

    def button(self,text,parent=None):
        def walk(w):
            for child in w.winfo_children():
                yield child;yield from walk(child)
        return next(w for w in walk(parent or self.app.page) if w.winfo_class()=='Button' and w.cget('text')==text)

    def draft(self,d,value):
        d.draft.delete('1.0','end');d.draft.insert('1.0',value)

    def wait_resources(self):
        deadline = time.monotonic() + 5
        while self.app.game_resources.busy and time.monotonic() < deadline:
            self.app.root.update()
            time.sleep(.01)
        self.assertFalse(self.app.game_resources.busy)

    def inline_resource_inspection(self, root):
        from app.game_data import service
        bundle = service.validate(store.read_json(service.cache_path(root)))
        return bundle, '游戏资料已准备。'

    def test_dictionary_first_screen_does_not_wait_for_validation_and_keeps_selection(self):
        from app.game_data import service
        from tests.test_game_resources import fake_game
        self.seed()
        config = store.read_json(self.config)
        config['builtins_enabled'] = True
        store.atomic_write_json(self.config, config)
        service.prepare(self.root, fake_game(self.root / 'installation'))
        entered, release = threading.Event(), threading.Event()
        original = service.validate
        owner = threading.get_ident()
        def delayed(bundle):
            self.assertNotEqual(threading.get_ident(), owner)
            entered.set()
            # The first continuous-page build can exceed five seconds on a
            # loaded desktop. Keep validation held until the test releases it;
            # this guard only bounds a broken fixture, not UI startup latency.
            if not release.wait(30): raise TimeoutError('fixture release missing')
            return original(bundle)
        with patch.object(service, '_inspect_process', side_effect=self.inline_resource_inspection), \
                patch.object(service, 'validate', side_effect=delayed) as validate:
            try:
                self.app.open_page('dictionary')
                d = self.app.dictionary
                self.assertTrue(entered.wait(2))
                self.assertNotIn('fixture beacon', {r['key'] for r in d.rows})
                self.assertIn('校验中', d.resource_status.cget('text'))
                self.assertTrue(any(r['key'] == 'rejuvenator' for r in d.rows))
                self.choose(d, 'rejuvenator')
                d.keyword.set('rejuv'); d.refresh()
                editor = str(d.draft)
                pulse = []
                self.app.root.after(0, lambda: pulse.append(True))
                self.app.root.update()
                self.assertTrue(pulse)
                for _ in range(3):
                    self.app.open_page('settings'); self.app.open_page('dictionary')
                d = self.app.dictionary
                self.assertEqual(d.selected['key'], 'rejuvenator')
                editor = str(d.draft)
            finally:
                release.set()
            self.wait_resources()
            self.assertEqual(validate.call_count, 1)
        self.assertEqual(d.keyword.get(), 'rejuv')
        self.assertEqual(str(d.draft), editor)
        self.assertEqual(d.selected['key'], 'rejuvenator')
        d.keyword.set('');d.refresh()
        self.assertTrue(any(r['key'] == 'fixture beacon' for r in d.rows))
        archive = self.root / 'installation/steamapps/common/Deadlock/game/citadel/pak01_000.vpk'
        archive.write_bytes(archive.read_bytes() + b'changed')
        d.resources.inspect()
        d.refresh()
        self.assertFalse(any(r['key'] == 'fixture beacon' for r in d.rows))
        self.wait_resources()
        self.assertIn('暂不可用', d.resources.message)

    def test_settings_reentry_reuses_validation_and_completion_ignores_destroyed_dictionary(self):
        from app.game_data import service
        from tests.test_game_resources import fake_game
        service.prepare(self.root, fake_game(self.root / 'installation'))
        with patch.object(service, '_inspect_process', side_effect=self.inline_resource_inspection), \
                patch.object(service, 'validate', wraps=service.validate) as validate:
            self.app.open_page('dictionary')
            old = self.app.dictionary
            self.app.open_page('api')
            self.wait_resources()
            self.assertTrue(old.resource_status.winfo_exists())
            self.assertIs(old,self.app.dictionary)
            for _ in range(20):
                self.app.open_page('settings'); self.app.root.update()
                self.app.open_page('api'); self.app.root.update()
            self.assertEqual(validate.call_count, 1)
            self.assertFalse(self.errors)

    def test_resource_result_changed_after_completion_is_discarded(self):
        from app.game_data import service
        from tests.test_game_resources import fake_game
        service.prepare(self.root, fake_game(self.root / 'installation'))
        self.app.open_page('dictionary')
        resources = self.app.game_resources
        deadline = time.monotonic() + 5
        while resources.events.empty() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse(resources.events.empty())
        archive = self.root / 'installation/steamapps/common/Deadlock/game/citadel/pak01_000.vpk'
        archive.write_bytes(archive.read_bytes() + b'changed after worker completed')
        resources.poll()
        self.assertEqual(resources.terms, {})
        self.wait_resources()
        self.assertEqual(resources.terms, {})
        self.assertFalse(any(row['key'] == 'fixture beacon' for row in self.app.dictionary.rows))

    def test_background_preparation_keeps_restart_activation_rule(self):
        from app.game_data import service
        from tests.test_game_resources import fake_game
        game = fake_game(self.root / 'installation')
        resources = self.app.game_resources
        resources.prepare(game)
        self.wait_resources()
        self.assertIn('重启助手后用于对局翻译', resources.message)
        self.assertEqual(service.catalogue('terms', self.root), {})
        self.app.open_page('dictionary')
        self.assertTrue(any(row['english'] == 'Fixture Beacon' for row in resources.records))
        service._activated.cache_clear()
        self.assertTrue(service.catalogue('terms', self.root))

    def test_seven_nav_and_independent_usage_and_unknown_error(self):
        self.assertEqual(list(self.app.nav_buttons),['home','send','dictionary','recognition','api','cost','settings'])
        for name,current in (('home','home'),('ingame','recognition'),('cost','cost')):
            self.assertTrue(self.app.open_page(name));self.assertEqual(self.app.current,current)
        self.assertTrue(self.app.cost_controls['trend'].winfo_manager())
        self.assertFalse(self.app.open_page('typo'))
        self.assertIn('打不开',self.app.status.cget('text'))
        self.assertTrue(self.app.open_page('home'));self.assertEqual(self.app.current,'home')
        self.assertEqual(self.app.title_label.cget('text'),'')

    def test_api_draft_survives_navigation_and_focusout_never_saves(self):
        self.app.open_page('api');c=self.app.api_controls
        before=Path(self.config).read_bytes()
        c['key'].set('fixture-draft-key');c['model'].set('draft-model')
        c['endpoint'].set('https://draft.invalid/chat/completions')
        c['entry'].event_generate('<FocusOut>');self.app.root.update()
        self.assertEqual(Path(self.config).read_bytes(),before)
        self.assertEqual(c['dirty'].cget('text'),'未保存')
        self.app.open_page('send');self.app.open_page('api');c=self.app.api_controls
        self.assertEqual(c['key'].get(),'fixture-draft-key')
        self.assertEqual(c['model'].get(),'draft-model')
        self.assertEqual(c['endpoint'].get(),'https://draft.invalid/chat/completions')
        self.assertEqual(Path(self.config).read_bytes(),before)
        c['save']();self.assertEqual(c['dirty'].cget('text'),'已保存')
        self.assertEqual(store.read_json(self.config)['api_key'],'fixture-draft-key')

    def test_local_text_scroll_does_not_also_move_page(self):
        from types import SimpleNamespace
        self.app.open_page('home');self.app._scrolling=True
        source=self.app.receive_messages.view
        self.app.root.update()
        self.app.page_callbacks.cancel_owner('home')
        self.app.receive_messages.following=False
        source.configure(state='normal');source.insert('1.0','long text\n'*100)
        source.configure(state='disabled');self.app.root.update();source.yview_moveto(.3)
        self.app.root.update_idletasks()
        self.assertLess(source.yview()[1],1)
        with patch.object(self.app.canvas,'yview_scroll') as scroll:
            self.app._wheel(SimpleNamespace(widget=self.app.receive_messages.view,delta=-120))
            scroll.assert_not_called()
            self.app._wheel(SimpleNamespace(widget=self.app.page,delta=-120))
            scroll.assert_not_called()
            self.app.root.after(40,self.app.root.quit)
            self.app.root.mainloop()
            scroll.assert_called_once_with(60,'units')

    def test_current_problem_does_not_repeat_historical_failures(self):
        from gui.workspace import current_problem
        config=dict(translate_api=True,api_key='fixture-key')
        state=dict(at=100,translation_unavailable={'none':20})
        kwargs=dict(data=state,config=config,word='运行中',why='正在接收',now=101)
        self.assertEqual(current_problem(**kwargs),'正在接收')
        config['api_key']=''
        self.assertEqual(current_problem(**kwargs),'未配置密钥（翻译接口）')
        state['at']=0
        self.assertEqual(current_problem(**kwargs),'等待当前诊断记录')

    def test_application_ack_stays_on_originating_page(self):
        self.app.open_page('api')
        with patch('app.runtime.config_application.application_state',return_value='pending') as ack:
            self.app.api_controls['save']()
            self.app.open_page('send');self.app.set_status('发言页草稿')
            ack.return_value='applied'
            end=time.monotonic()+.55
            while time.monotonic()<end:self.app.root.update();time.sleep(.01)
        self.assertEqual(self.app.current,'send')
        self.assertEqual(self.app.status.cget('text'),'发言页草稿')
        self.app.open_page('api');self.assertIn('已应用',self.app.status.cget('text'))

    def test_model_and_key_patch_verified_persist_across_reopen(self):
        self.app.open_page('api');controls=self.app.api_controls
        self.assertEqual(str(controls['box'].cget('state')),'normal')
        self.assertEqual(controls['model'].get(), 'legacy-model')
        controls['model'].set('deepseek-v4-pro');controls['key'].set('fixture-new-key')
        ConfigRepository(self.config).save({'width':640,'unknown':{'keep':2}})
        self.button('保存').invoke()
        disk=store.read_json(self.config)
        self.assertEqual((disk['model'],disk['api_key']),('deepseek-v4-pro','fixture-new-key'))
        self.assertEqual((disk['endpoint'],disk['width'],disk['unknown']),('https://custom.invalid/v1',640,{'keep':2}))
        self.assertIn('启动后生效',self.app.status.cget('text'));self.assertNotIn('已应用',self.app.status.cget('text'))
        self.app.open_page('home');self.app.open_page('api')
        self.assertEqual(self.app.api_controls['model'].get(),'deepseek-v4-pro')
        other=App(str(self.root))
        try:
            other.open_page('api');self.assertEqual(other.api_controls['model'].get(),'deepseek-v4-pro')
        finally:other.root.destroy()

    def test_new_api_draft_is_not_marked_applied_by_old_save_ack(self):
        self.app.open_page('api');c=self.app.api_controls
        with patch('app.runtime.config_application.application_state',return_value='pending') as ack:
            c['save']();c['model'].set('unsaved-model');ack.return_value='applied'
            end=time.monotonic()+.55
            while time.monotonic()<end:self.app.root.update();time.sleep(.01)
        self.assertEqual(self.app.status.cget('text'),'未保存')
        self.assertEqual(c['dirty'].cget('text'),'未保存')

    def test_provider_preset_custom_endpoint_and_explicit_connection_test(self):
        self.app.open_page('api');controls=self.app.api_controls
        controls['provider'].set('DeepSeek');controls['select_provider']()
        self.assertEqual(controls['endpoint'].get(),'https://api.deepseek.com/chat/completions')
        self.assertEqual(controls['model'].get(),'deepseek-flash')
        self.assertEqual(tuple(controls['box'].cget('values')), ('deepseek-flash', 'deepseek-v4-pro'))
        controls['model'].set('deepseek-v4-pro')
        controls['save']()
        self.assertEqual(store.read_json(self.config)['model'], 'deepseek-v4-pro')
        controls['provider'].set('阿里云百炼（北京）');controls['select_provider']()
        self.assertEqual(tuple(controls['box'].cget('values')), ('qwen-plus', 'qwen-max'))
        controls['provider'].set('自定义兼容接口');controls['select_provider']()
        self.assertEqual(tuple(controls['box'].cget('values')), ())
        controls['endpoint'].set('https://custom.invalid/chat/completions')
        controls['model'].set('custom-translator')
        with patch('app.translation.client.ChatCompletionClient.request') as request:
            controls['save']()
            request.assert_not_called()
        disk=store.read_json(self.config)
        self.assertEqual((disk['provider'],disk['model']),('custom','custom-translator'))
        self.assertEqual(disk['endpoint'],'https://custom.invalid/chat/completions')
        self.assertEqual(disk['api_key'],'fixture-key')
        self.assertEqual(ConfigRepository(self.config).load(environment={}).key_source, 'none')
        controls['key'].set('fixture-custom-key')
        controls['save']()
        with patch('app.config.providers.test_connection',return_value=(True,'连接成功')) as request:
            self.app.connection_controls['button'].invoke()
            end=time.monotonic()+2
            while (time.monotonic()<end and
                   '连接成功' not in self.app.connection_controls['status'].cget('text')):
                self.app.root.update();time.sleep(.01)
            request.assert_called_once()
            self.assertEqual(request.call_args.args[0]['api_key'], 'fixture-custom-key')
            self.assertIn('已保存密钥测试：连接成功',self.app.connection_controls['status'].cget('text'))

    def test_connection_result_is_stale_after_draft_change_without_navigation(self):
        import threading
        started,release=threading.Event(),threading.Event()
        def blocked(*args,**kwargs):
            started.set();release.wait(2);return True,'连接成功'
        self.app.open_page('api')
        with patch('app.config.providers.test_connection',side_effect=blocked):
            self.app.connection_controls['button'].invoke();self.assertTrue(started.wait(1))
            self.app.api_controls['model'].set('another-model');release.set()
            end=time.monotonic()+2
            while time.monotonic()<end and '过期' not in self.app.connection_controls['status'].cget('text'):
                self.app.root.update();time.sleep(.01)
            self.assertIn('过期',self.app.connection_controls['status'].cget('text'))
            self.assertEqual(self.app.current,'api')

    def wait_region(self):
        end=time.monotonic()+4
        while time.monotonic()<end and self.app.game_settings['state']['busy']:
            self.app.root.update();time.sleep(.01)
        self.assertFalse(self.app.game_settings['state']['busy'],self.app.status.cget('text'))

    def test_region_reset_keeps_legacy_data_and_actual_pixels(self):
        from tests.test_region_calibration import calibration
        ConfigRepository(self.config).save(dict(capture_preset='1920x1080',capture_calibration=calibration()))
        self.app.open_page('ingame')
        with patch('gui.region.screen_size',return_value=(1920,1080)):
            self.app.game_settings['reset']()
            self.assertEqual(store.read_json(self.config)['capture_preset'],'1920x1080')
            self.assertEqual(store.read_json(self.config)['capture_calibration'],{})
            self.assertIn('参考范围',self.app.game_settings['region_status'].cget('text'))

    def test_region_diagnostic_shows_exact_crop_and_cleans_on_navigation(self):
        from PIL import Image
        self.app.open_page('ingame')
        with patch('gui.region.screen_size',return_value=(1920,1080)),patch('gui.region.CAPTURE_DELAY_MS',0), \
             patch('gui.region.capture_game_frame',return_value=Image.new('RGB',(1920,1080),'white')), \
             patch('gui.game_settings.diagnostic_read',return_value=(Image.new('RGB',(1411,432)),'raw OCR message')) as read:
            self.app.region_test['button'].invoke();self.wait_region()
            self.assertIn('raw OCR message',self.app.region_test['preview']['raw'].get('1.0','end'))
            self.assertEqual(str(self.app.region_test['preview']['raw'].cget('state')),'disabled')
            window=self.app.region_test['preview']['window']
            self.app.open_page('home');self.assertFalse(window.winfo_exists())
            read.assert_called_once()

    def test_region_failed_capture_preserves_config_and_restores_panel(self):
        from gui.region import CaptureError
        self.app.open_page('ingame');before=Path(self.config).read_bytes()
        with patch('gui.region.screen_size',return_value=(1920,1080)),patch('gui.region.CAPTURE_DELAY_MS',0), \
             patch('gui.region.capture_game_frame',side_effect=CaptureError('游戏不在前台')):
            self.app.region_test['button'].invoke();self.wait_region()
        self.assertEqual(Path(self.config).read_bytes(),before)
        self.assertEqual(self.app.root.state(),'normal');self.assertIn('游戏不在前台',self.app.status.cget('text'))

    def test_region_countdown_navigation_restores_panel_and_does_not_capture(self):
        self.app.open_page('ingame')
        with patch('gui.region.screen_size',return_value=(1920,1080)),patch('gui.region.capture_game_frame') as capture:
            self.app.region_test['button'].invoke();self.assertEqual(self.app.root.state(),'withdrawn')
            self.app.open_page('home');self.app.root.update()
            self.assertEqual(self.app.root.state(),'normal');capture.assert_not_called()

    def test_empty_and_mask_never_replace_secret_and_failure_has_no_success(self):
        self.app.open_page('api');c=self.app.api_controls
        c['save']();self.assertEqual(store.read_json(self.config)['api_key'],'fixture-key')
        c['key'].set('********');c['save']();self.assertIn('保存失败',self.app.status.cget('text'))
        c['key'].set('fixture-new-key')
        with patch.object(ConfigRepository,'save_api_profile',return_value=False):c['save']()
        self.assertIn('保存失败',self.app.status.cget('text'));self.assertEqual(c['key'].get(),'fixture-new-key')
        self.assertEqual(store.read_json(self.config)['api_key'],'fixture-key')

    def test_saving_explicit_key_replaces_environment_fallback(self):
        original=gui.pages._load_config
        with patch('gui.pages._load_config',side_effect=lambda root:ConfigRepository(self.config).load(environment={'DEEPSEEK_API_KEY':'fixture-environment-key'})):
            self.app.open_page('api');c=self.app.api_controls
            c['provider'].set('DeepSeek');c['select_provider']()
            c['key'].set('fixture-new-key');c['save']()
            self.assertEqual(gui.pages._load_config(self.app.root_dir).key_source, 'config')
            self.assertEqual(store.read_json(self.config)['api_key'],'fixture-new-key')

    def test_save_and_runtime_apply_are_distinct(self):
        self.app.open_page('api')
        for state,expected in (('pending','等待'),('applied','已应用'),('failed','应用失败')):
            with patch('app.runtime.config_application.application_state',return_value=state):
                self.app.api_controls['save']()
            self.assertIn(expected,self.app.status.cget('text'))

    def test_legacy_personal_file_is_preserved_and_excluded_from_dictionary(self):
        glossary = Path(self.glossary)
        store.save_glossary_file(glossary, {'legacy phrase': store.glossary_entry('旧词条')})
        before = glossary.read_bytes()
        d = self.dictionary()
        d.keyword.set('legacy phrase')
        d.refresh()
        self.assertEqual(d.rows, [])
        self.assertEqual(glossary.read_bytes(), before)

        glossary.write_text('{broken', encoding='utf-8')
        d.keyword.set('')
        d.refresh()
        self.assertIn('seven', {row['key'] for row in d.rows})
        self.assertEqual(glossary.read_text(encoding='utf-8'), '{broken')

    def test_switch_failure_reverts_checkbox_and_model_save_failure_keeps_choice(self):
        d=self.dictionary()
        self.button('▸  匹配预览').invoke()
        def walk(w):
            for c in w.winfo_children():yield c;yield from walk(c)
        switch=next(w for w in walk(self.app.workspace.frames['dictionary']) if 'Checkbutton' in w.winfo_class())
        with patch.object(ConfigRepository,'save',return_value=False):switch.invoke()
        self.assertFalse(d.builtins.get());self.assertIn('保存失败',self.app.status.cget('text'))
        self.app.open_page('api');controls=self.app.api_controls;controls['model'].set('deepseek-v4-pro')
        with patch.object(ConfigRepository,'save_api_profile',return_value=False):self.button('保存').invoke()
        self.assertEqual(controls['model'].get(),'deepseek-v4-pro');self.assertIn('保存失败',self.app.status.cget('text'))
        self.assertEqual(store.read_json(self.config)['model'],'legacy-model')

    def test_small_settings_show_only_useful_controls_and_no_learning(self):
        self.app.open_page('settings');self.app.root.update()
        self.assertEqual(tuple(self.app.close_controls['box'].cget('values')),('退出助手','收起到托盘'))
        self.app.close_controls['variable'].set('收起到托盘');self.app.close_controls['save']()
        self.assertEqual(store.read_json(self.config)['close_action'],'tray')
        self.app.open_page('home');self.app.open_page('settings')
        self.assertEqual(self.app.close_controls['variable'].get(),'收起到托盘')

    def test_close_and_page_switch_cancel_callbacks_without_stopping_translator(self):
        d=self.dictionary();self.choose(d,'seven')
        self.app.open_page('home');self.assertTrue(self.app.page_callbacks._pending)
        pending=set(self.app.page_callbacks._pending)
        self.app.open_page('api');self.assertEqual(self.app.page_callbacks._pending,pending)
        with patch.object(overlay_ui.Overlay,'close_assistant') as close:
            self.app.root.destroy();close.assert_not_called()
        self.assertFalse(self.app.page_callbacks._pending);self.assertFalse(self.app.window_callbacks._pending)

    def test_dictionary_add_visible_at_fullscreen_and_two_scalings(self):
        d = self.dictionary()
        original_scaling = self.app.root.tk.call('tk', 'scaling')
        self.addCleanup(self.app.root.tk.call, 'tk', 'scaling', original_scaling)
        for scale in (1.33, 1.67):
            self.app.root.tk.call('tk', 'scaling', scale)
            self.app.root.state('zoomed')
            self.app.root.update()
            bottom = self.app.canvas.winfo_rooty() + self.app.canvas.winfo_height()
            for button in (self.button('＋ 新增术语'),):
                self.assertTrue(button.winfo_ismapped())
                self.assertLessEqual(button.winfo_rooty() + button.winfo_height(), bottom)
                self.assertLessEqual(button.winfo_rootx() + button.winfo_width(),
                                     self.app.canvas.winfo_rootx() + self.app.canvas.winfo_width())

    def test_feedback_primary_actions_export_safe_bundle_and_open_folder(self):
        import zipfile
        from gui import feedback
        from app.runtime.diagnostics import record

        self.assertTrue(record(self.root, 'translation', 'failed', code='api-test',
                               provider='deepseek', http_status=401))
        self.app.open_page('settings')
        self.app.root.update()
        controls = self.app.feedback_controls
        self.assertIn('HTTP 401', controls['recent'].cget('text'))
        self.assertEqual(controls['action'].cget('text'), '打开接口配置')
        controls['action'].invoke()
        self.assertEqual(self.app.current, 'api')
        self.app.open_page('settings')
        self.assertNotIn('mark', controls)
        destination = self.root/'feedback-fixture'
        with patch('gui.feedback.bundle_directory',return_value=destination), \
                patch('os.startfile') as reveal, \
                patch('urllib.request.urlopen') as request:
            controls['export'].invoke()
            reveal.assert_called_once_with(str(destination))
            request.assert_not_called()
        with zipfile.ZipFile(next(destination.glob('*.zip'))) as archive:
            self.assertIn('状态.json', archive.namelist())
            self.assertNotIn('自选文字.txt', archive.namelist())
            self.assertIn('60 分钟', json.loads(archive.read('状态.json'))['诊断保留'])

    def test_display_only_font_slider_preserves_other_config(self):
        self.app.open_page('ingame');self.app.root.update()
        def walk(w):
            for child in w.winfo_children():yield child;yield from walk(child)
        scales=[w for w in walk(self.app.page) if w.winfo_class() in {'Scale','TScale'}]
        self.assertEqual(len(scales), 1)
        preview = self.app.display_preview
        scales[0].set(16)
        self.app.root.update()
        original = preview.bbox('reference')
        translated = preview.bbox('translation')
        self.assertEqual(preview.reference_font.cget('size'), -16)
        scales[0].set(30)
        self.app.root.update()
        self.assertEqual(preview.bbox('reference'), original)
        self.assertNotEqual(preview.bbox('translation'), translated)
        scales[0].set(20)
        self.app.root.after(500,self.app.root.quit);self.app.root.mainloop()
        self.assertEqual(store.read_json(self.config)['font_size'],20)
        self.assertEqual(store.read_json(self.config)['unknown'],{'keep':1})
        self.app.open_page('settings')
        with patch('app.platform.launcher.set_autostart',return_value=(True,'saved')) as start:
            self.app.startup_control.invoke();self.assertTrue(start.called)

    def test_preview_shell_and_api_fields_have_the_approved_geometry(self):
        self.app.open_page('api');self.app.root.geometry('1210x850+20+20');self.app.root.update()
        # The ribbon grows with Windows DPI; keep its text readable while
        # reserving most of the viewport for native editing controls.
        nav_width=self.app.nav.winfo_width()
        widest=max(self.app.th.font_nav.measure(parts['button'].cget('text'))
                   for parts in self.app.nav_buttons.values())
        self.assertGreaterEqual(nav_width,widest+38)
        self.assertLess(nav_width,self.app.root.winfo_width()*.4)
        self.assertEqual(self.app.page.cget('bg'),gui.pages.COLORS['shell'])
        controls=self.app.api_controls
        self.assertLessEqual(abs(controls['box'].winfo_rootx()-controls['entry'].winfo_rootx()),2)
        self.assertLess(controls['box'].winfo_rooty()+controls['box'].winfo_height(),controls['entry'].winfo_rooty())
        self.assertGreater(controls['box'].winfo_width(),300)
        self.assertGreater(controls['entry'].winfo_width(),300)
        self.assertEqual(controls['box'].winfo_class(),'TCombobox')
        self.assertEqual(controls['entry'].winfo_class(),'Entry')

    def test_card_pool_scrolls_to_last_game_term_and_keeps_selection(self):
        d = self.dictionary()
        self.app.root.geometry('1210x850+20+20');self.app.root.update()
        self.assertLess(len(d.list.buttons), 12)
        last = d.rows[-1]
        button = d.list.reveal(last['key'])
        self.app.root.update()
        self.assertGreaterEqual(button.winfo_rooty(), d.list.canvas.winfo_rooty())
        self.assertLessEqual(button.winfo_rooty() + button.winfo_height(),
                             d.list.canvas.winfo_rooty() + d.list.canvas.winfo_height())
        button.invoke()
        editor = str(d.draft)
        d.refresh()
        self.assertEqual(d.selected['key'], last['key'])
        self.assertEqual(str(d.draft), editor)

    def test_game_terms_are_grouped_and_category_searches_are_combined(self):
        d = self.dictionary()
        d.resources.records = [dict(english='Avalanche', chinese='雪崩', category='技能'),
                               dict(english='Zenith', chinese='天顶', category='英雄'),
                               dict(english='Beacon', chinese='信标', category='物品'),
                               dict(english='Anchor', chinese='锚点', category='英雄'),
                               dict(english='Barricade', chinese='路障', category='物品')]
        d.refresh()
        self.assertEqual([row['original'] for row in d.rows[:5]],
                         ['Anchor', 'Zenith', 'Barricade', 'Beacon', 'Avalanche'])
        d.category.set('装备')
        d.category_filter.event_generate('<<ComboboxSelected>>')
        self.app.root.update()
        self.assertEqual([row['original'] for row in d.rows], ['Barricade', 'Beacon'])
        d.keyword.set('信标')
        d.refresh()
        self.assertEqual([row['original'] for row in d.rows], ['Beacon'])

    def test_native_gold_slider_can_be_dragged_and_persisted(self):
        self.app.open_page('ingame');self.app.root.geometry('1210x850+20+20');self.app.root.update()
        def walk(w):
            for child in w.winfo_children():yield child;yield from walk(child)
        scale=next(w for w in walk(self.app.page) if w.winfo_class()=='TScale')
        before=float(scale.get());y=scale.winfo_height()//2
        x=next(x for x in range(scale.winfo_width()) if 'slider' in scale.identify(x,y).lower())
        scale.event_generate('<Button-1>',x=x,y=y)
        scale.event_generate('<B1-Motion>',x=scale.winfo_width()-15,y=y)
        scale.event_generate('<ButtonRelease-1>',x=scale.winfo_width()-15,y=y)
        self.app.root.update();self.app.root.after(500,self.app.root.quit);self.app.root.mainloop()
        self.assertGreater(float(scale.get()),before)
        self.assertEqual(store.read_json(self.config)['font_size'],int(float(scale.get())))

    def test_real_home_feedback_reads_waiting_and_drawn_counts_separately(self):
        desktop.translator_is_running.return_value=True
        path=store.data_path(self.root,'runtime.json')
        data=dict(at=time.time(),game=True,game_foreground=True,ocr_confirmed=3,translated=2,
                  display_translation_drawn=1,display_layout_waiting=1)
        self.assertTrue(store.atomic_write_json(path,data))
        self.app.open_page('home');self.app.root.update()
        self.assertFalse(self.app.diagnostic_controls['body'].winfo_manager())
        self.app.diagnostic_controls['toggle']()
        self.assertIn('得到译文 2',self.app.display_counts.cget('text'))
        self.assertIn('已绘制译文 1',self.app.display_counts.cget('text'))
        self.assertIn('显示空间不足',self.app.display_feedback.cget('text'))
        self.assertTrue(self.app.display_feedback.winfo_manager())
        self.assertTrue(store.atomic_write_json(path,{**data,'at':time.time(),
            'display_translation_drawn':2,'display_layout_waiting':0,'ui_status':'显示空间已恢复'}))
        self.app.root.after(1600,self.app.root.quit);self.app.root.mainloop()
        self.assertIn('已绘制译文 2',self.app.display_counts.cget('text'))
        self.assertEqual(self.app.display_feedback.cget('text'),'显示空间已恢复')
        old=self.app.display_feedback
        self.app.open_page('api');self.app.root.update()
        self.assertTrue(old.winfo_exists())

    def test_page_switch_retains_card_bindings_and_display_controls_until_close(self):
        self.seed();d=self.dictionary();self.app.root.update()
        self.app.open_page('home');self.app.root.update()
        self.app.diagnostic_controls['toggle']()
        old=self.app.display_counts
        self.app.open_page('api');self.app.root.update()
        self.assertTrue(old.winfo_exists())
        self.assertIs(d,self.app.dictionary)
        self.app.root.destroy()
        self.assertNotIn(old, old.master.children.values())
        self.assertFalse(self.app.page_callbacks._pending)

    def test_native_panel_shows_untranslated_reasons_and_clears_on_refresh(self):
        path=store.data_path(self.root,'runtime.json')
        state=dict(at=time.time(),ocr_confirmed=3,translated=1,display_translation_drawn=1,
                   translation_unavailable={'pending':1,'none':1},ui_status='视觉采集异常：隔离故障')
        store.atomic_write_json(path,state)
        with patch.object(gui.pages,'status_of',return_value=('运行中','isolated', '#000000')):
            self.app.open_page('home');self.app.root.update()
            self.app.diagnostic_controls['toggle']()
            feedback=self.app.display_feedback.cget('text')
            self.assertIn('在线翻译未启用',feedback)
            self.assertIn('未配置密钥（翻译接口）',feedback)
            self.assertIn('视觉采集异常',feedback)
            self.assertIn('\n',feedback)
            self.assertTrue(self.app.display_feedback.winfo_manager())
            self.assertTrue(self.app.diagnostic_controls['body'].winfo_manager())
            state.update(at=time.time(),translation_unavailable={},ui_status='')
            store.atomic_write_json(path,state)
            self.app.root.after(1600,self.app.root.quit);self.app.root.mainloop()
            self.assertEqual(self.app.display_feedback.cget('text'),'')
            self.assertEqual(self.app.display_feedback.cget('text'),'')
        self.app.open_page('api');self.app.root.update()
        def texts(w):
            values=[]
            for child in w.winfo_children():
                try: values.append(str(child.cget('text')))
                except self.app.th.tk.TclError: pass
                values.extend(texts(child))
            return values
        self.assertTrue(any('API Key' in value for value in texts(self.app.page)))
        self.assertFalse(any('Claude' in value or '兜底' in value for value in texts(self.app.page)))

    def test_continuous_heading_has_no_duplicate_city_banner_at_high_dpi(self):
        from gui.decoration import CityArt
        root=self.app.root
        def walk(widget):
            for child in widget.winfo_children():yield child;yield from walk(child)
        for scaling in (1.332282448377581,2.0):
            root.tk.call('tk','scaling',scaling)
            self.app.open_page('cost');root.update()
            self.assertFalse(any(isinstance(w,CityArt) for w in walk(self.app.page)))
            self.assertTrue(self.app.cost_controls['refresh_button'].winfo_ismapped())

    def test_trend_axes_dates_and_peak_are_inside_canvas_at_fullscreen_scaling(self):
        from datetime import date,timedelta
        from gui.usage_charts import UsageChart
        from app.storage import usage
        from app.storage.accounting import empty_costs
        root=self.app.root; scaling=root.tk.call('tk','scaling')
        window=self.app.th.tk.Toplevel(root)
        chart=UsageChart(window,self.app.th,mode='trend',inspect=lambda value:None,height=145)
        chart.pack(fill='x')
        try:
            for scale in (1.333,2.0,2.667):
                root.tk.call('tk','scaling',scale)
                for width,count in ((1600,7),(1600,30),(850,30)):
                    with self.subTest(scale=scale,width=width,count=count):
                        rows=[]
                        for i in range(count):
                            bucket=usage.empty_bucket();bucket['api_attempts']=1
                            fee=empty_costs();fee.update(known_attempts=1,known_amount=.0084 if i==1 else .0004)
                            bucket['request_cost']=fee
                            rows.append(((date(2026,10,1)+timedelta(days=i)).isoformat(),bucket))
                        window.geometry(f'{width}x600');root.update()
                        chart.set_rows(rows);root.update();chart.draw()
                        self.assertGreaterEqual(chart.winfo_height(),280)
                        for item in chart.find_all():
                            box=chart.bbox(item)
                            self.assertGreaterEqual(box[0],0)
                            self.assertGreaterEqual(box[1],0)
                            self.assertLessEqual(box[2],chart.winfo_width())
                            self.assertLessEqual(box[3],chart.winfo_height())
                        dates=[chart.bbox(item) for item in chart.find_withtag('date-label')]
                        for first,second in zip(dates,dates[1:]):self.assertLess(first[2],second[0])
                        labels=[chart.itemcget(item,'text') for item in chart.find_withtag('date-label')]
                        self.assertEqual(labels[0],'10/01');self.assertEqual(labels[-1],f'10/{count:02}')
                        self.assertEqual(len(chart.find_withtag('peak-label')),1)
                        # A missing amount must break the curve, never imply zero expense.
                        rows[2][1]['request_cost'].update(known_attempts=0,unknown_attempts=1)
                        chart.set_rows(rows);root.update()
                        self.assertEqual(len(chart.find_withtag('trend-line')),count-3)
                        for _stamp,bucket in rows:
                            bucket.clear();bucket.update(usage.empty_bucket())
                        chart.set_rows(rows);root.update()
                        self.assertFalse(chart.find_withtag('peak-label'))
                        self.assertTrue(any(chart.itemcget(i,'text')=='暂无请求费用记录'
                                            for i in chart.find_all() if chart.type(i)=='text'))
        finally:
            window.destroy();root.tk.call('tk','scaling',scaling)

    def test_model_rows_keep_text_bars_and_all_three_rows_separate_at_high_dpi(self):
        from gui.usage_charts import UsageChart
        from app.storage import usage
        from app.storage.accounting import empty_costs
        rows=[]
        for name,attempts,tokens,amount in (('deepseek-flash',185,12600,.0306),
                                           ('历史模型未知',4,1205,.0072),
                                           ('deepseek-v4-flash',14,1087,.0025)):
            bucket=usage.empty_bucket();bucket.update(api_attempts=attempts,total_tokens=tokens)
            fee=empty_costs();fee.update(known_amount=amount,known_attempts=attempts)
            bucket['request_cost']=fee;rows.append((name,bucket))
        root=self.app.root
        scaling=root.tk.call('tk','scaling')
        window=self.app.th.tk.Toplevel(root)
        chart=UsageChart(window,self.app.th,mode='models',inspect=lambda value:None,height=82)
        chart.pack(fill='x')
        try:
            for scale in (1.333,2.0,2.667):
                root.tk.call('tk','scaling',scale)
                for width in (1600,850):
                    with self.subTest(scale=scale,width=width):
                        window.geometry(f'{width}x550');root.update()
                        chart.set_rows(rows);root.update();chart.draw()
                        boxes=[chart.bbox(item) for item in chart.find_all() if chart.type(item)=='text']
                        bars=[chart.bbox(item) for item in chart.find_all() if chart.type(item)=='line']
                        self.assertEqual(len(boxes),9)
                        for i in range(0,9,3):
                            name,amount,stats=boxes[i:i+3]
                            self.assertLessEqual(name[2],amount[0])
                            self.assertLessEqual(amount[2],stats[0])
                        for box in boxes+bars:
                            self.assertGreaterEqual(box[1],0)
                            self.assertLessEqual(box[2],chart.winfo_width())
                            self.assertLessEqual(box[3],chart.winfo_height())
                        for name in boxes[::3]:
                            for bar in bars:
                                self.assertTrue(name[2]<=bar[0] or bar[2]<=name[0]
                                                or name[3]<=bar[1] or bar[3]<=name[1])
        finally:
            window.destroy();root.tk.call('tk','scaling',scaling)

if __name__=='__main__':unittest.main()
