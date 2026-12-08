"""Actual Tk layout and drag controls using disposable records only."""

import app.platform.desktop as desktop
from pathlib import Path
import tempfile
import traceback
import unittest
from unittest.mock import patch

from app.storage import store
from gui.app import App
from gui.appearance import EntryCards
from gui.theme import Theme


class DictionaryControlTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = store.data_path(self.root, 'config.json')
        store.atomic_write_json(self.config, dict(api_key='', builtins_enabled=False,
                                                 budget_session=3.5, budget_daily=8.0))
        running = patch.object(desktop, 'translator_is_running', return_value=False)
        running.start()
        self.addCleanup(running.stop)
        self.app = App(str(self.root))
        self.errors = []
        self.app.root.report_callback_exception = lambda *args: self.errors.append(''.join(traceback.format_exception(*args)))
        self.addCleanup(self.app.root.destroy)

    def test_cost_action_removed_without_resetting_existing_budgets(self):
        self.app.open_page('cost')
        self.app.root.update()
        def visit(widget):
            for child in widget.winfo_children():
                yield child
                yield from visit(child)
        labels = [widget.cget('text') for widget in visit(self.app.page)
                  if widget.winfo_class() in {'Button', 'TButton'}]
        self.assertNotIn('设置与预算', labels)
        self.assertIn('刷新', labels)
        config = store.read_json(self.config)
        self.assertEqual((config['budget_session'], config['budget_daily']), (3.5, 8.0))


class ScrollbarDragTests(unittest.TestCase):
    def test_both_lines_fit_at_multiple_scales_and_last_row_remains_selectable(self):
        import gc
        for scale in (1.33,1.67,2.,2.5):
            with self.subTest(scale=scale):
                th=Theme('Two-line layout check',size='760x480')
                root=th.root
                try:
                    root.tk.call('tk','scaling',scale)
                    selected=[]
                    cards=EntryCards(root,th,selected.append)
                    rows=[dict(key=str(i),original='sample phrase '+str(i),translation='中文译文完整显示',source_label='我的词条') for i in range(100)]
                    cards.set_rows(rows,None,'formal');root.update()
                    for parts in cards.cards.values():
                        zh=parts['translation'];card=parts['card']
                        self.assertGreaterEqual(zh.winfo_height(),zh.winfo_reqheight())
                        self.assertLessEqual(zh.winfo_rooty()+zh.winfo_reqheight(),card.winfo_rooty()+card.winfo_height()-10)
                    cards.reveal('99').invoke();root.update()
                    self.assertEqual(selected,['99'])
                    self.assertLess(len(cards.buttons),12)
                    parts=cards.cards['99']
                    self.assertGreaterEqual(parts['translation'].winfo_height(),parts['translation'].winfo_reqheight())
                    self.assertLessEqual(parts['card'].winfo_rooty()+parts['card'].winfo_height(),cards.canvas.winfo_rooty()+cards.canvas.winfo_height())
                finally:
                    root.destroy();gc.collect()

    def test_visible_rail_in_narrow_layout_and_real_drag_reaches_last_rows(self):
        th = Theme('Scrollbar check', size='340x420')
        root = th.root
        self.addCleanup(root.destroy)
        cards = EntryCards(root, th, lambda _: None)
        rows = [dict(key=str(i), original=f'phrase {i}', translation='译文') for i in range(100)]
        for tab in ('formal', 'review', 'processed'):
            cards.set_rows(rows, None, tab)
            cards.canvas.yview_moveto(0)
            cards._render()
            root.update()
            bar = cards.scroll
            self.assertTrue(bar.winfo_ismapped())
            self.assertGreaterEqual(bar.winfo_width(), 14)
            self.assertLessEqual(bar.winfo_x() + bar.winfo_width(), bar.master.winfo_width())
            x = bar.winfo_width() // 2
            sliders = [y for y in range(bar.winfo_height()) if bar.identify(x, y).split('.')[-1] in {'slider', 'thumb'}]
            slider = sliders[len(sliders) // 2]
            bar.event_generate('<ButtonPress-1>', x=x, y=slider)
            root.update()
            bar.event_generate('<B1-Motion>', x=x, y=bar.winfo_height() - 2, state=0x100)
            bar.event_generate('<ButtonRelease-1>', x=x, y=bar.winfo_height() - 2)
            root.update()
            self.assertGreater(cards.canvas.yview()[0], .8)
            self.assertIn('99', cards.buttons)
        cards.set_rows([], None, 'processed')
        root.update()
        self.assertTrue(cards.scroll.winfo_ismapped())
        self.assertEqual(cards.scroll.get(), (0.0, 1.0))


if __name__ == '__main__':
    unittest.main()
