import unittest,json,tempfile
from pathlib import Path
import core,leader_ui

class LeaderUiTests(unittest.TestCase):
    def setUp(self):self.leaders=leader_ui.load_leaders()
    def test_unconfirmed_and_china_only_removed(self):
        self.assertEqual(len(self.leaders),73)
        self.assertFalse({'1301','1303','1304','1307','1312','1315'}&{i['id'] for i in self.leaders})
    def test_male_animal_list_is_exactly_user_requested(self):
        expected={'1001','1401','1202','1302','1212','1313','1004','1104','1404','1604','1005','1115','1415','1516','1107','1417','1317','1325','1305','1407','1321'}
        self.assertEqual({i['id'] for i in self.leaders if i['hideWithMaleAnimal']},expected)
        self.assertEqual(len(leader_ui.visible_leaders(self.leaders,True)),52)
    def test_drache_needs_a_real_mod_like_other_leaders(self):
        self.assertFalse(leader_ui.visible_leaders(self.leaders,True,True,set()))
        owned={'1224','1227','1406','1601','1603','1605','1232'}
        for group in (owned,owned|{'1007'}):
            visible=leader_ui.visible_leaders(self.leaders,True,True,group)
            self.assertEqual({i['id'] for i in visible},group)
    def test_eleventh_pack_and_extra_leader(self):
        from PIL import Image
        roster={c['id']:c for c in self.leaders}
        for lid,name,cl in [('1221','피아시',1),('1225','밤피',5),('1234','[크리스마스] 호짱',4),('1321','아르비아',1)]:
            rec=roster[lid]
            self.assertEqual((rec['name'],rec['classId']),(name,cl))
            self.assertEqual(rec['releaseLabel'].startswith('제11탄'),lid!='1321')
            with Image.open(leader_ui.ASSETS/'faces'/(lid+'.png')) as face:
                self.assertEqual(face.size,(64,64))
                face.verify()
    def test_battle_pass_seasons_and_arbia_filter(self):
        import re
        passes={int(m[1]):r['id'] for r in self.leaders if (m:=re.match(r'배틀패스 시즌 (\d+)',r['releaseLabel']))}
        self.assertEqual(set(passes),set(range(1,20)))
        self.assertEqual(passes[19],'1321')
        for hide_unowned in (True,False):
            for hide_male in (True,False):
                visible=leader_ui.visible_leaders(self.leaders,hide_male,hide_unowned,{'1321'})
                self.assertEqual(any(i['id']=='1321' for i in visible),not hide_male)
    def test_filters_preserve_release_order(self):
        filtered=leader_ui.visible_leaders(self.leaders,True,True,{'1224','1227','1406','1601','1603','1605','1232'})
        keys=[(i['classId'],i['releaseOrder'],int(i['id'])) for i in filtered]
        self.assertEqual(keys,sorted(keys))
    def test_identical_duplicate_bundles_do_not_create_variants(self):
        with tempfile.TemporaryDirectory(dir=core.HOME/'tmp') as temp:
            entries=[dict(leader_id='1224',status='분류 완료',source=str(Path(temp)/folder/'AB/ABC'),stable_name='name',source_sha='same') for folder in ('one','two')]
            self.assertEqual(len(leader_ui.variants_for(entries,'1224')),1)
            entries[1]['source_sha']='different'
            self.assertEqual(len(leader_ui.variants_for(entries,'1224')),2)
    def test_external_note_does_not_create_a_fake_mod_bundle(self):
        self.assertEqual(leader_ui.variants_for([],'1007'),[])

if __name__=='__main__':unittest.main()
