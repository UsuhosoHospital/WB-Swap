from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace as NS
import app,core,wb_workflow as wf,tkinter as tk,card_mode,time,json

class Startup(TestCase):
    def test_bundle_path(self):
        with TemporaryDirectory() as t:
            dat=Path(t)/'ShadowverseWB_Data/Persistent/dat';dat.mkdir(parents=True)
            folder=Path(t)/'한글 번들';folder.mkdir()
            other=Path(t)/'other';other.mkdir()
            wf.remember_bundle(dat,folder)
            self.assertEqual(wf.saved_bundle(dat),str(folder))
            wf.remember_bundle(dat,other)
            self.assertEqual(wf.saved_bundle(dat),str(folder))
            wf.remember_bundle(dat,other,True)
            self.assertEqual(wf.saved_bundle(dat),str(other))
            other.rmdir()
            self.assertFalse(wf.saved_bundle(dat))
            wf.bundle_record(dat).write_text('{')
            self.assertFalse(wf.saved_bundle(dat))

    def test_new_portable(self):
        with TemporaryDirectory() as t,patch.object(core,'HOME',Path(t)):
            dat=Path(t)/'ShadowverseWB_Data/Persistent/dat';dat.mkdir(parents=True)
            folder=Path(t)/'번들';folder.mkdir()
            wf.remember_bundle(dat,folder)
            root=tk.Tk();root.withdraw()
            seq=[]
            def scan(*args):
                seq.append('leaders');return []
            def cards(*args):
                seq.append('cards');return NS(slots={},groups=[('테스트','기본',[None,None])],errors={})
            with patch.object(wf,'detect_game_installation',return_value=(dat.parent.parent.parent,dat)),patch.object(core.Catalog,'scan',return_value=object()) as cat,patch.object(core,'get_base'),patch.object(core,'scan_mods',scan),patch.object(card_mode,'Library',cards):
                a=app.App(root,auto=True,test=True,preferences_path=Path(t)/'new.json')
                try:
                    self.assertEqual(a.mod.get(),str(folder))
                    limit=time.monotonic()+8
                    while not a.work.lib and time.monotonic()<limit:
                        root.update();time.sleep(.02)
                    self.assertEqual(seq,['leaders','cards'])
                    self.assertFalse(a.work.card)
                    a.work.switch(True)
                    self.assertEqual(a.work.results,a.work.lib.groups)
                    self.assertEqual(a.work.mode,0)
                    self.assertEqual(cat.call_count,1)
                finally:
                    a.work.pool.shutdown(cancel_futures=True)
                    for tid in root.tk.splitlist(root.tk.call('after','info')):root.after_cancel(tid)
                    root.destroy()

