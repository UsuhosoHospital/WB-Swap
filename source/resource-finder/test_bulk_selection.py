import unittest, tempfile, tkinter as tk
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
import app, card_mode, core

class BulkTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)
        root=tk.Tk()
        root.withdraw()
        def cleanup():
            self.a.stop_checks()
            self.a.work.pool.shutdown(cancel_futures=True)
            for tid in root.tk.splitlist(root.tk.call('after','info')):root.after_cancel(tid)
            root.destroy()
        self.addCleanup(cleanup)
        self.a=app.App(root,auto=False,test=True)
        self.w=self.a.work

    def test_leaders(self):
        a,w=self.a,self.w
        a.hide_male.set(False)
        a.library=[dict(leader_id=lid,status='분류 완료',source=str(self.path/lid/'AB/hash'),stable_name='UI/test',source_sha=lid,old_hash='A'*26) for lid in ('1224','1221','1007')]
        a.filter_changed()
        a.click_leader('1221')
        a.click_leader('1224',True)
        self.assertEqual(a.selected,'1224')
        w.select_all(NS(widget=a.root))
        self.assertEqual(set(a.picked),{'1224','1221','1007'})
        self.assertEqual(a.selected,'1224')
        w.bulk_enabled(False)
        self.assertEqual(a.disabled,set(a.picked))
        w.bulk_enabled(True)
        self.assertFalse(a.disabled)
        w.select(0,NS(state=0))
        w.select_all(NS(widget=a.root))
        self.assertEqual(w.selection,{0})
        w.bulk_clear()
        self.assertEqual(a.selected,'1007')
        self.assertFalse(a.picked)
        a.click_leader('1221')
        a.click_leader('1224',True)
        a.sessions['1221']='fake'
        a.disabled.add('1221')
        a.catalog=NS(signature='abc',resolve=lambda name:{'hash':'demo'})
        def run(job,done):done(job())
        with patch.object(a,'run',run),patch.object(a,'refresh_connected_dds'),patch.object(app.messagebox,'askokcancel',return_value=True),patch.object(core,'guard_game_closed'),patch.object(core.Catalog,'scan',return_value=a.catalog),patch.object(core,'restore') as restore,patch.object(app.workflow,'apply_enabled',return_value={'sessions':{'1224':'new'},'restored':['1221'],'skipped':[],'leaders':2}) as apply:
            a.apply()
            restore.assert_not_called()
            apply.assert_called_once()
            self.assertEqual(apply.call_args.kwargs['sessions']['1221'],'fake')
            self.assertEqual({i['leader_id'] for i in apply.call_args.args[2]},{'1224','1221'})
            self.assertEqual(a.sessions,{'1224':'new'})

    def test_cached_click_does_not_prepare(self):
        from leader_cache import identity
        a=self.a
        a.catalog=NS(signature='test',resolve=lambda name:{'hash':'new'})
        a.library=[dict(leader_id='1224',status='분류 완료',source=str(self.path/str(i)/'AB/hash'),
                        stable_name='UI/test',source_sha=str(i),old_hash='A'*26) for i in range(2)]
        a.checks={identity(i):dict(status='적용 준비 완료',missing_count=1,cleanup=False) for i in a.library}
        with patch.object(core,'prepare',side_effect=AssertionError('unexpected prepare')),patch.object(a,'run') as run:
            a.click_leader('1224')
            a.choose_slot(1)
            self.assertEqual(a.plans[0]['missing_count'],1)
            a.click_leader('1007')
            a.click_leader('1224')
            self.assertEqual(a.active_slot,1)
            run.assert_not_called()
        a.catalog=NS(signature='test',resolve=lambda name:{'hash':'new'})
        with patch.object(a,'run',side_effect=lambda job,done:job()),patch.object(core.Catalog,'scan',return_value=a.catalog),patch.object(app.workflow,'apply_enabled',return_value={'sessions':{}}) as apply:
            a.apply()
            self.assertEqual(apply.call_args.args[2][0]['source_sha'],'1')
            self.assertNotIn('staged',apply.call_args.args[2][0])

    def test_card_mode_action_buttons(self):
        a,w=self.a,self.w
        w.switch(True)
        self.assertFalse(a.leader_actions.winfo_manager())
        self.assertTrue(a.card_actions.winfo_manager())
        self.assertTrue(all(b.instate(['disabled']) for b in a.card_buttons.values()))
        w.lib=NS(slots={},groups=[],errors={})
        w.controls()
        self.assertEqual([k for k,b in a.card_buttons.items() if b.instate(['!disabled'])],['changes','restore_all'])
        w.selection={('test',True)}
        w.update_count()
        with patch.object(w,'apply') as apply:
            for key,params in (('changes',dict(changes=True)),('selected',{}),
                               ('restore_all',dict(all_cards=True,restore=True)),('restore_selected',dict(restore=True))):
                a.card_buttons[key].invoke()
                apply.assert_called_once_with(**params)
                apply.reset_mock()
        a.busy=True
        w.controls()
        self.assertTrue(all(b.instate(['disabled']) for b in a.card_buttons.values()))
        a.busy=False
        w.switch(False)
        self.assertTrue(a.leader_actions.winfo_manager())
        self.assertFalse(a.card_actions.winfo_manager())
        self.assertEqual(a.apply_button.cget('text'),'선택한 모드 수동 적용')
        self.assertEqual(a.restore_button.cget('text'),'적용 전 파일 복원')

    def test_cards(self):
        w=self.w
        w.card=True
        lib=w.lib=card_mode.Library.__new__(card_mode.Library)
        lib.home=self.path
        lib.off={'outside','a'}
        lib.slots={k:NS(skin=k!='c',applied=False) for k in 'abc'}
        w.results=[('A','',['a','b']),('B','',['c',None])]
        w.bulk_all()
        with patch.object(core,'write_json',wraps=core.write_json) as save:
            w.bulk_enabled(False)
            save.assert_called_once()
            self.assertEqual(lib.off,{'a','b','outside'})
            w.bulk_enabled(True)
            self.assertEqual(lib.off,{'outside'})
            self.assertEqual(card_mode.read(self.path/'disabled.json',[]),['outside'])


