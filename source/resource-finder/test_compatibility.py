import unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
import queue
import core

def asset(kind,name='',tree=None,data=b''):
    value=SimpleNamespace(m_Name=name,m_Script=data)
    return SimpleNamespace(type=SimpleNamespace(name=kind),path_id=1,
        assets_file=SimpleNamespace(objects={1:None}),read=lambda:value,
        read_typetree=lambda:tree or {})

class CompatibilityTests(unittest.TestCase):
    def test_update_check_runs_once_per_app_launch_without_recurring_timer(self):
        import app
        ui=app.App.__new__(app.App);ui.update_checked=False;ui.root=Mock()
        with patch.object(app.threading,'Thread') as thread:
            ui.check_updates();ui.check_updates()
            thread.assert_called_once();thread.return_value.start.assert_called_once()
        ui.root.after.assert_not_called()
    def test_missing_notice_covers_success_failure_and_persisted_state(self):
        import leader_ui
        items=[dict(resource_warning=dict(missing_resources=['a','b'],applicable=True)),{}]
        self.assertEqual(leader_ui.missing_notice(items,[dict(status='적용 준비 완료',missing_count=2),dict(status='이미 적용됨')]),('필요한 파일 2개 부족 (모드 적용 가능)',True))
        self.assertEqual(leader_ui.missing_notice(items,[dict(status='확인 필요',error='dangling reference'),dict(status='이미 적용됨')]),('필요한 파일 2개 부족 (모드 적용 불가능)',False))
        self.assertEqual(leader_ui.missing_notice(items,[]),('필요한 파일 2개 부족 (모드 적용 가능)',True))
        items[0]['resource_warning']['applicable']=False
        self.assertEqual(leader_ui.missing_notice(items,[])[1],False)
        self.assertEqual(leader_ui.missing_notice([{}],[]),('',False))
    def test_self_contained_bundle_with_fewer_effect_objects_is_valid(self):
        core.validate_mod_resources(SimpleNamespace(objects=[asset('Texture2D','body'),asset('TextAsset','body.atlas',data=b'body.png\nsize: 20,20')]))
    def test_dangling_reference_still_blocks(self):
        with self.assertRaisesRegex(ValueError,'참조하는 구성'):
            core.validate_mod_resources(SimpleNamespace(objects=[asset('GameObject',tree={'nested':[{'m_FileID':0,'m_PathID':99}]})]))
    def test_external_and_null_references_are_not_dangling_local_objects(self):
        core.validate_mod_resources(SimpleNamespace(objects=[asset('GameObject',tree={'refs':[{'m_FileID':1,'m_PathID':99},{'m_FileID':0,'m_PathID':0}]})]))
    def test_missing_atlas_image_still_blocks(self):
        with self.assertRaisesRegex(ValueError,'아틀라스의 이미지'):
            core.validate_mod_resources(SimpleNamespace(objects=[asset('TextAsset','body.atlas',data=b'body.png\nsize: 20,20')]))
    def test_reference_ids_are_checked_within_their_serialized_file(self):
        one=asset('GameObject',tree={'m_FileID':0,'m_PathID':2});two=asset('GameObject');two.path_id=2
        with self.assertRaisesRegex(ValueError,'참조하는 구성'):
            core.validate_mod_resources(SimpleNamespace(objects=[one,two]))
    def test_right_character_opens_release_only_when_available(self):
        import app
        ui=app.App.__new__(app.App);ui.egg_preview=Mock();ui.new_release={'url':'https://github.com/UsuhosoHospital/WB-Swap/releases/tag/v0.6.5'}
        with patch.object(app.webbrowser,'open_new_tab') as open_tab:
            ui.character_click(True);open_tab.assert_called_once_with(ui.new_release['url']);ui.egg_preview.assert_not_called()
            ui.character_click(False,True);self.assertEqual(open_tab.call_count,2);ui.egg_preview.assert_not_called()
            ui.character_click(False);ui.egg_preview.assert_called_once_with(False)
        ui.new_release=None;ui.character_click(True);self.assertEqual(ui.egg_preview.call_args.args,(True,))
    def test_update_result_does_not_end_an_active_mod_operation(self):
        import app
        ui=app.App.__new__(app.App);ui.jobs=queue.Queue();ui.root=Mock();ui.busy=True;ui.show_update_notice=Mock()
        ui.jobs.put(('update',{'version':'0.6.5'}));ui.poll()
        self.assertTrue(ui.busy);ui.show_update_notice.assert_called_once_with({'version':'0.6.5'})

if __name__=='__main__':unittest.main()
