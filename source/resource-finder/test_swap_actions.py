"""Source-only checks. All writes are confined to temporary directories."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch
import zipfile

import app
import card_view
import core
import specialk_mods as sk
import wb_workflow as workflow


class Value:
    def __init__(self,value=''):self.value=value
    def set(self,value):self.value=value
    def get(self):return self.value


class StartupAndBackup(TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory=Path(tmp.name).resolve()
        a=self.a=app.App.__new__(app.App)
        a.test=a.busy=False
        a.root=Mock()
        a.studio_loading=None
        a.sk=Value()
        a.status=Value()
        a.sk_search=Mock()
        a.sk_label=Mock()
        a.save_prefs=Mock()
        a.remember_bundle=Mock()
        a.inspect=Mock()
        self.profile=self.directory/'Special K/Profiles'/sk.PROFILE
        self.profile.mkdir(parents=True)
        self.textures=self.profile/'SK_Res/inject/textures'

    def test_first_run_one_result_is_saved_before_single_inspection(self):
        a=self.a
        events=[]
        a.save_prefs.side_effect=lambda:events.append(('saved',a.sk.get()))
        a.inspect.side_effect=lambda startup:events.append(('inspected',startup,a.sk.get()))
        with patch.object(sk,'discover',return_value=[self.textures]),patch.object(app.sk_picker.tk,'Toplevel') as window:
            a.startup_scan()
            window.assert_not_called()
        self.assertEqual(events,[('saved',str(self.textures)),('inspected',True,str(self.textures))])
        self.assertEqual(a.sk_search.configure.call_args.kwargs['text'],'검색 완료')
        self.assertFalse(self.textures.exists())
        dat=self.directory/'ShadowverseWB_Data/Persistent/dat'
        dat.mkdir(parents=True)
        workflow.mirror_preferences(dat,dict(special_k_directory=a.sk.get()))
        loaded=workflow.load_preferences(dat,{},self.directory/'new.json')
        self.assertEqual(loaded['special_k_directory'],a.sk.get())
        with patch.object(sk,'discover') as discover:
            a.startup_scan()
            discover.assert_not_called()

    def test_multiple_profiles_choose_or_cancel_and_manual_search_preserves_previous(self):
        a=self.a
        other=self.directory/'other/textures'
        other.mkdir(parents=True)
        choices=[self.textures,other]
        with patch.object(sk,'discover',return_value=choices),patch.object(app.sk_picker,'choose',side_effect=[None,other,None]) as pick:
            a.startup_scan()
            self.assertEqual(a.sk.get(),'')
            a.inspect.assert_called_once_with(startup=True)
            pick.assert_called_once_with(a.root,choices,'')
            a.startup_scan()
            self.assertEqual(a.sk.get(),str(other))
            a.search_sk()
            self.assertEqual(a.sk.get(),str(other))
            self.assertEqual(a.inspect.call_count,2)

    def test_no_profile_and_busy_during_startup(self):
        a=self.a
        a.busy=True
        with patch.object(sk,'discover',return_value=[]) as discover,patch.object(app.sk_picker,'choose') as picker:
            a.startup_scan()
            discover.assert_not_called()
            a.busy=False
            a.root.after.call_args.args[1]()
            picker.assert_not_called()
            a.inspect.assert_called_once_with(startup=True)
            self.assertEqual(a.sk.get(),'')
            self.assertEqual(a.status.get(),'')
            a.search_sk()
            self.assertIn('찾지 못했습니다',a.status.get())

    def test_backup_click_includes_custom_selection_and_does_not_patch(self):
        a=self.a
        self.textures.mkdir(parents=True)
        (self.textures/'1.dds').write_bytes(b'DDS source')
        a.sk.set(str(self.textures))
        a.mod=Value()
        a.dat=Value()
        a.backup=Value(str(self.directory/'backup'))
        a.disabled={'1224'}
        a.selected_slots={'1605':1}
        a.slot_folders={'1605':['first','second']}
        a.log=Mock()
        a.mark_applied=Mock()
        a.patch_complete=Mock()
        a.run=Mock(side_effect=lambda job,done:done(job()))
        with patch.object(core,'HOME',self.directory/'data'),patch.object(app.messagebox,'showinfo') as info:
            a.busy=True
            a.backup_all_mods()
            a.run.assert_not_called()
            a.busy=False
            a.backup_all_mods()
            info.assert_called_once()
        a.mark_applied.assert_not_called()
        a.save_prefs.assert_not_called()
        a.patch_complete.assert_called_once()
        self.assertIn('Special K DDS 1개',a.patch_complete.call_args.args[0])
        result,=self.directory.rglob('*.zip')
        with zipfile.ZipFile(result) as archive:
            manifest=json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['selection']['disabled'],['1224'])
            self.assertEqual(manifest['selection']['selected_mod_slots'],{'1605':1})
            self.assertEqual(manifest['selection']['leader_mod_folders'],a.slot_folders)
            self.assertEqual(archive.read('SpecialK/textures/1.dds'),b'DDS source')


class CardActions(TestCase):
    def setUp(self):
        a=self.a=app.App.__new__(app.App)
        a.root=Mock()
        a.status=Value()
        a.patch_complete=Mock()
        a.log=Mock()
        a.busy=False
        a.run=Mock(side_effect=lambda job,done:done(job()))
        w=self.w=card_view.Workspace.__new__(card_view.Workspace)
        a.work=w
        w.a=a
        w.card=True
        w.selection={('visible',False),('visible',True)}
        w.results=[('visible','pack',['visible',None])]
        w.schedule=Mock()
        w.sync=Mock(side_effect=lambda force,then:then())
        lib=w.lib=Mock()
        lib.connected=lib.off=set()
        lib.errors={}
        lib.cat.dat='test'
        lib.index.warnings=[]
        lib.skipped=0
        lib.changed_keys.return_value={'hidden','visible'}
        lib.targets.side_effect=lambda keys,restore:[NS(key=k,filename=k+'.dds') for k in (keys if keys is not None else ('hidden','visible','new'))]
        lib.apply.return_value=(0,0)

    def test_scope_is_independent_of_search_and_deduplicates_the_same_stage(self):
        with patch.object(card_view.messagebox,'askokcancel',return_value=True):
            for command,keys,restore,force in (
                    (lambda:self.w.apply(changes=True),{'hidden','visible'},False,False),
                    (self.w.apply,{'visible'},False,True),
                    (lambda:self.w.apply(all_cards=True,restore=True),None,True,True),
                    (lambda:self.w.apply(restore=True),{'visible'},True,True),
                    (self.a.scan,None,False,True)):
                command()
                self.assertEqual(self.w.sync.call_args.args[0],force)
                self.assertEqual(self.w.lib.targets.call_args.args,(keys,restore))
                self.assertEqual(self.w.lib.apply.call_args.args[1],restore)
        self.assertEqual(self.w.lib.apply.call_count,5)
        self.w.lib.changed_keys.assert_called_once()

    def test_no_selection_no_pending_and_cancel_do_not_apply(self):
        w=self.w
        w.selection=set()
        with patch.object(card_view.messagebox,'askokcancel',return_value=False) as ask:
            w.apply()
            w.apply(restore=True)
            w.sync.assert_not_called()
            w.lib.changed_keys.return_value=set()
            w.apply(changes=True)
            ask.assert_not_called()
            self.assertIn('변경 사항이 없습니다',self.a.status.get())
            w.apply(all_cards=True,restore=True)
            ask.assert_called_once()
            self.assertIn('모든 카드',ask.call_args.args[1])
        w.lib.apply.assert_not_called()
        self.a.run.assert_not_called()
