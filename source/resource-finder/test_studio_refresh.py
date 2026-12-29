"""Live MOD changes using temporary folders and a hidden WB Swap window."""
from pathlib import Path
import tempfile
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

import core, app, leader_cache, wb_workflow as wf


class Refresh(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.mods=self.base/'mods'
        self.studio=self.mods/'.wb-swap/leader-studio'
        self.enterContext(patch.object(core,'HOME',self.base/'data'))
        self.enterContext(patch.object(core,'scan_mods',side_effect=AssertionError('full scan')))
        self.enterContext(patch.object(core.Catalog,'scan',side_effect=AssertionError('catalog rescan')))
        self.cat=Mock()
        self.cat.resolve.return_value={'hash':'CURRENT'}

    def notify(self,slot,action='save',removed=(),lid='1605'):
        folder=self.studio/lid/str(slot)
        core.write_json(folder/'change.json',dict(leader_id=lid,slot=slot,action=action,
                        removed=list(map(str,removed)),change=uuid.uuid4().hex))

    def save(self,slot,removed=(),lid='1605'):
        folder=self.studio/lid/str(slot)
        rev=uuid.uuid4().hex
        data=rev.encode()
        row=dict(leader_id=lid,studio_slot=slot,source='0.bundle',source_sha=core.digest(data),
                 old_hash='OLD',stable_name='UI/pict_leader_'+lid,status='분류 완료')
        core.write_json(folder/rev/'items.json',[row])
        (folder/rev/'0.bundle').write_bytes(data)
        core.write_json(folder/'current.json',dict(revision=rev))
        self.notify(slot,removed=removed,lid=lid)
        return folder/rev/'0.bundle'

    def window(self):
        root=tk.Tk()
        root.withdraw()
        a=app.App(root,auto=False,test=True)
        def cleanup():
            a.stop_checks()
            a.work.pool.shutdown(cancel_futures=True)
            for tid in root.tk.splitlist(root.tk.call('after','info')):root.after_cancel(tid)
            root.destroy()
        self.addCleanup(cleanup)
        a.mod.set(str(self.mods))
        a.hide_male.set(False)
        self.enterContext(patch.object(a.work,'thumb'))
        self.enterContext(patch.object(a,'save_prefs',side_effect=AssertionError('unexpected preference write')))
        return a

    def reconcile(self,a):
        a.studio_activated(SimpleNamespace(widget=a.root))
        a.poll_studio()
        a.studio_pending[0].result(timeout=5)
        a.poll_studio()

    def test_preview_startup_overwrite_delete_and_visibility(self):
        first=self.save(5)
        a=self.window()
        self.reconcile(a)
        self.assertIn('1605',dict(a.icon_cells))
        a.choose_leaders(['1605'])
        self.assertEqual(a.active_slot,4)
        self.assertEqual(Path(a.items[0]['source']),first)
        self.assertEqual(a.plans,[{'status':'검사 대기'}])
        a.work.selection.add(0)
        sibling=self.save(1)
        with patch.object(core,'studio_items',wraps=core.studio_items) as read:
            self.reconcile(a)
            self.reconcile(a)
            read.assert_called_once_with(None,self.mods,only=('1605',1))
        self.assertEqual(a.work.selection,{0})
        self.assertEqual(a.active_slot,4)
        next_file=self.save(5)
        self.reconcile(a)
        self.assertEqual(Path(a.items[0]['source']),next_file)
        self.assertEqual(len(a.library),2)
        for slot in (5,1):
            (self.studio/'1605'/str(slot)/'current.json').unlink()
            self.notify(slot,'delete')
            self.reconcile(a)
            if slot==5:
                self.assertEqual(Path(a.items[0]['source']),sibling)
                self.assertEqual(a.active_slot,0)
        self.assertFalse(a.library or a.picked or a.items)
        self.assertNotIn('1605',dict(a.icon_cells))
        self.assertEqual(first.read_bytes(),first.parent.name.encode())

    def test_scanned_revision_unrelated_selection_and_restored_file(self):
        first=self.save(3)
        a=self.window()
        a.catalog=self.cat
        a.library=core.studio_items(self.cat,self.mods)
        missing=self.mods/'bundle/AB/missing'
        restored=self.mods/'bundle/AB/restored'
        restored.parent.mkdir(parents=True)
        restored.write_bytes(b'original')
        for path,lid in ((missing,'1605'),(restored,'1605'),(missing,'1224')):
            a.library.append(dict(leader_id=lid,source=str(path),old_hash='OLD',source_sha=path.name,
                                  stable_name=path.name,status='분류 완료'))
        a.render_roster()
        a.choose_leaders(['1224'])
        other=a.variants()
        with patch.object(core,'studio_items',wraps=core.studio_items) as read, \
                patch.object(core,'prepare',return_value={'status':'적용 준비 완료'}) as check:
            self.reconcile(a)
            read.assert_not_called()
            check.assert_not_called()
            new=self.save(5,[missing,restored])
            self.reconcile(a)
            read.assert_called_once_with(self.cat,self.mods,only=('1605',5))
            check.assert_called_once()
            self.assertIsNone(check.call_args.args[-1])
        self.assertEqual(a.picked,['1224'])
        self.assertIs(a.variants(),other)
        self.assertEqual({Path(i['source']) for i in a.library if i['leader_id']=='1605'},{first,new,restored})
        self.assertEqual(restored.read_bytes(),b'original')
        slot=a.variants('1605')[4]['items'][0]
        self.assertEqual(a.checks[leader_cache.identity(slot)]['status'],'적용 준비 완료')

    def test_stale_worker_and_corrupt_slot_do_not_overwrite_or_block(self):
        self.save(1)
        a=self.window()
        a.busy=True
        a.poll_studio()
        self.assertIsNone(a.studio_pending)
        a.busy=False
        a.poll_studio()
        a.studio_pending[0].result(timeout=5)
        a.library=[]
        a.poll_studio()
        self.assertFalse(a.studio_seen or a.library)
        bad=self.save(2)
        bad.write_bytes(b'tampered')
        self.reconcile(a)
        self.assertTrue(wf.available_slot(a.variants('1605'),0))
        self.assertNotIn(('1605',2),a.studio_seen)
        bad.write_bytes(bad.parent.name.encode())
        self.reconcile(a)
        self.assertTrue(wf.available_slot(a.variants('1605'),1))
