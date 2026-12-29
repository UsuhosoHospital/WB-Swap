import unittest,tempfile,json
from pathlib import Path
from unittest.mock import patch
import core
import wb_workflow as workflow

class WorkflowTests(unittest.TestCase):
    def test_steam_library_resolves_dat(self):
        with tempfile.TemporaryDirectory(dir=core.HOME/'tmp') as tmp:
            dat=Path(tmp)/'steamapps/common/ShadowverseWB/ShadowverseWB_Data/Persistent/dat';dat.mkdir(parents=True)
            game=dat.parents[2];child=game/'other/subdirectory';child.mkdir(parents=True)
            for folder in (Path(tmp),game.parent,game.parent.parent,game,dat.parent.parent,dat.parent,dat,child):
                with self.subTest(folder=folder):self.assertEqual(workflow.resolve_dat(folder),dat.resolve())
    def test_epic_top_library_launcher_and_game_children(self):
        with tempfile.TemporaryDirectory(dir=core.HOME/'tmp') as tmp:
            epic=Path(tmp)/'Epic Games';(epic/'Launcher').mkdir(parents=True)
            game=epic/'Library/ShadowverseWorldsBeyONv4y';dat=game/'ShadowverseWB_Data/Persistent/dat';dat.mkdir(parents=True)
            child=game/'other/subdirectory';child.mkdir(parents=True)
            for folder in (Path(tmp),epic,epic/'Launcher',game.parent,game,dat.parent.parent,dat.parent,dat,child):
                with self.subTest(folder=folder):self.assertEqual(workflow.resolve_dat(folder),dat.resolve())
    def test_steam_client_finds_external_library_from_vdf(self):
        with tempfile.TemporaryDirectory(dir=core.HOME/'tmp') as tmp:
            client=Path(tmp)/'Steam';(client/'steamapps').mkdir(parents=True)
            library=Path(tmp)/'External Steam Library';dat=library/'steamapps/common/ShadowverseWB/ShadowverseWB_Data/Persistent/dat';dat.mkdir(parents=True)
            manifest='"libraryfolders" { "1" { "path" '+json.dumps(str(library))+' } }'
            (client/'steamapps/libraryfolders.vdf').write_text(manifest,encoding='utf-8')
            for folder in (client,client/'steamapps'):self.assertEqual(workflow.resolve_dat(folder),dat.resolve())
    def test_multiple_installations_require_choice_and_keep_saved_choice(self):
        with tempfile.TemporaryDirectory(dir=core.HOME/'tmp') as tmp:
            steam=Path(tmp)/'SteamLibrary/steamapps/common/ShadowverseWB/ShadowverseWB_Data/Persistent/dat';steam.mkdir(parents=True)
            epic=Path(tmp)/'Epic Games/Library/ShadowverseWorldsBeyONv4y/ShadowverseWB_Data/Persistent/dat';epic.mkdir(parents=True)
            with self.assertRaises(workflow.MultipleInstallations) as caught:workflow.resolve_dat(tmp)
            self.assertEqual(set(caught.exception.candidates),{steam.resolve(),epic.resolve()})
            self.assertEqual(workflow.resolve_dat(tmp,epic),epic.resolve())
            with self.assertRaises(workflow.MultipleInstallations):workflow.resolve_dat(tmp,Path(tmp)/'unrelated')
    def test_unrelated_dat_folder_is_not_a_game(self):
        with tempfile.TemporaryDirectory(dir=core.HOME/'tmp') as tmp:
            dat=Path(tmp)/'OtherGame/Persistent/dat';dat.mkdir(parents=True)
            with self.assertRaises(ValueError):workflow.resolve_dat(dat)
    def test_nonexistent_installation_is_rejected(self):
        with tempfile.TemporaryDirectory(dir=core.HOME/'tmp') as tmp:
            with self.assertRaises(ValueError):workflow.resolve_dat(Path(tmp)/'missing')
    def test_missing_library_requires_configuration(self):
        with self.assertRaises(ValueError):workflow.resolve_dat('')
    def test_saved_folder_order_and_five_slot_limit(self):
        with tempfile.TemporaryDirectory(dir=core.HOME/'tmp') as tmp:
            items=[dict(leader_id='1',status='분류 완료',source=str(Path(tmp)/str(i)/'AB/hash'),stable_name='asset',source_sha=str(i)) for i in range(6)]
            result=workflow.ordered_variants(items,'1',[str(Path(tmp)/'4'),str(Path(tmp)/'2')])
            self.assertEqual(len(result),5);self.assertEqual([Path(v['folder']).name for v in result[:2]],['4','2'])
    def fixture(self,tmp):
        return [dict(leader_id=lid,status='분류 완료',source=str(Path(tmp)/variant/'AB/hash'),stable_name=lid,source_sha=variant) for lid,variant in [('1','a'),('1','b'),('2','c')]]
    def test_disabled_excluded_and_selected_variant_applied(self):
        with tempfile.TemporaryDirectory(dir=core.HOME/'tmp') as tmp:
            items=self.fixture(tmp)
            def prepare(cat,item,base,stage):return dict(status='이미 적용됨',stable_name=item['stable_name'],target=item['stable_name'])
            with patch.object(core,'guard_game_closed'),patch.object(core,'prepare',side_effect=prepare) as prep,patch.object(core,'apply_plan',return_value=None) as apply:
                result=workflow.apply_enabled(object(),None,items,{'2'},{'1':1},{},tmp)
                self.assertEqual(prep.call_args.args[1]['source_sha'],'b');self.assertEqual(result['leaders'],1);self.assertEqual(len(apply.call_args.args[1]),1)
    def test_failed_preflight_never_writes(self):
        with tempfile.TemporaryDirectory(dir=core.HOME/'tmp') as tmp:
            with patch.object(core,'guard_game_closed'),patch.object(core,'prepare',side_effect=ValueError('invalid bundle')),patch.object(core,'apply_plan') as apply:
                with self.assertRaises(ValueError):workflow.apply_enabled(object(),None,self.fixture(tmp),set(),{},{},tmp)
                apply.assert_not_called()
    def test_batch_backup_split_restores_only_one_leader(self):
        with tempfile.TemporaryDirectory(dir=core.HOME/'tmp') as tmp:
            items=self.fixture(tmp);session=Path(tmp)/'session.json'
            def prepare(cat,item,base,stage):return dict(status='적용 준비 완료',stable_name=item['stable_name'],target=str(Path(tmp)/item['stable_name']),before_sha=None,after_sha='test')
            def apply(cat,plans,backup):
                core.write_json(session,dict(plans=plans,cleanups=[],completed=[0,1],state='applied'));return session
            with patch.object(core,'guard_game_closed'),patch.object(core,'prepare',side_effect=prepare),patch.object(core,'apply_plan',side_effect=apply):
                result=workflow.apply_enabled(object(),None,items,set(),{},{},tmp)
                self.assertEqual(set(result['sessions']),{'1','2'})
                for lid,path in result['sessions'].items():self.assertEqual([p['stable_name'] for p in json.loads(Path(path).read_text(encoding='utf-8'))['plans']],[lid])

if __name__=='__main__':unittest.main()
