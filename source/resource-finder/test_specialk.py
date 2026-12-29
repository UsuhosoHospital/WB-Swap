import tempfile,unittest,json
from pathlib import Path
from unittest.mock import patch
from PIL import Image
import core,specialk_mods as sk

class SpecialKTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=core.HOME/'tmp');self.root=Path(self.tmp.name)
        self.home=patch.object(core,'HOME',self.root/'app-data');self.home.start()
        self.guard=patch.object(core,'guard_game_closed');self.guard.start()
        self.source=self.root/'mods/AB123456.dds';self.source.parent.mkdir();Image.new('RGBA',(32,32),'red').save(self.source)
        self.item=dict(source=str(self.source),source_sha=core.digest(self.source.read_bytes()))
        self.target=self.root/'SK_Res/inject/textures';self.backup=self.root/'backups'
    def tearDown(self):self.guard.stop();self.home.stop();self.tmp.cleanup()
    def test_copy_disable_preserves_source_and_unrelated_files(self):
        before=self.source.read_bytes();sk.apply([sk.prepare(self.target,'1503',[self.item])],self.backup)
        other=self.target/'other.txt';other.write_text('keep')
        result=sk.apply([sk.prepare(self.target,'1503',[self.item],True)],self.backup)
        self.assertEqual(result['deleted'],1);self.assertFalse((self.target/self.source.name).exists());self.assertEqual(self.source.read_bytes(),before);self.assertTrue(other.exists())
    def test_modified_target_is_not_deleted(self):
        sk.apply([sk.prepare(self.target,'1503',[self.item])],self.backup)
        dst=self.target/self.source.name;dst.write_bytes(b'foreign')
        with self.assertRaises(ValueError):sk.prepare(self.target,'1503',[self.item],True)
        self.assertEqual(dst.read_bytes(),b'foreign')
    def test_dds_preview_flips_only_top_and_bottom_without_changing_source(self):
        image=Image.new('RGBA',(32,32),'blue')
        image.paste('red',(0,0,16,16));image.paste('green',(16,0,32,16))
        image.save(self.source)
        before=self.source.read_bytes();self.item['source_sha']=core.digest(before)
        _,size,preview=sk.preview(self.item)[0]
        self.assertEqual(size,(32,32))
        self.assertEqual(preview.getpixel((0,31)),image.getpixel((0,0)))
        self.assertEqual(preview.getpixel((31,31)),image.getpixel((31,0)))
        self.assertEqual(preview.getpixel((0,0)),image.getpixel((0,31)))
        self.assertEqual(self.source.read_bytes(),before)
    def test_preflight_race_aborts(self):
        plans=[sk.prepare(self.target,'1503',[self.item])];self.target.mkdir(parents=True);(self.target/self.source.name).write_bytes(b'changed')
        with self.assertRaises(ValueError):sk.apply(plans,self.backup)
    def test_variant_switch_removes_only_old_managed_files(self):
        sk.apply([sk.prepare(self.target,'1503',[self.item])],self.backup)
        second=self.source.with_name('12345678.dds');Image.new('RGBA',(32,32),'blue').save(second)
        item=dict(source=str(second),source_sha=core.digest(second.read_bytes()))
        result=sk.apply([sk.prepare(self.target,'1503',[item])],self.backup)
        self.assertEqual(result,dict(copied=1,deleted=1));self.assertFalse((self.target/self.source.name).exists());self.assertEqual((self.target/second.name).read_bytes(),second.read_bytes())
    def test_foreign_overwrite_is_backed_up(self):
        self.target.mkdir(parents=True);(self.target/self.source.name).write_bytes(b'previous DDS')
        sk.apply([sk.prepare(self.target,'1503',[self.item])],self.backup)
        self.assertTrue(any(p.read_bytes()==b'previous DDS' for p in self.backup.rglob('1503-*.dds')))
    def test_path_escape_and_profile_resolution(self):
        with self.assertRaises(ValueError):sk.target(self.target,'../12345678.dds')
        profile=self.root/'Special K/Profiles'/sk.PROFILE;profile.mkdir(parents=True)
        self.assertEqual(sk.texture_root(self.root/'Special K'),profile/'SK_Res/inject/textures')
    def test_installed_drache_is_archived_and_can_be_restored(self):
        self.target.mkdir(parents=True)
        installed=self.target/self.source.name;installed.write_bytes(self.source.read_bytes())
        assets=self.root/'assets';assets.mkdir()
        (assets/'leaders.json').write_bytes((sk.leader_ui.ASSETS/'leaders.json').read_bytes())
        (assets/'dds-known-files.json').write_text(json.dumps({installed.name:dict(leader_id='1007',sha256=self.item['source_sha'])}))
        with patch.object(sk.leader_ui,'ASSETS',assets):
            items=sk.scan_connected(self.target);self.assertEqual(len(items),1)
            self.assertEqual(items[0]['leader_id'],'1007')
            before=installed.read_bytes()
            sk.apply([sk.prepare(self.target,'1007',items,True)],self.root/'custom-backup')
            self.assertFalse(installed.exists())
            archive=sk.disabled_archive('1007')/installed.name
            self.assertEqual(archive.read_bytes(),before)
            self.assertTrue(archive.is_relative_to(sk.core.HOME))
            items=sk.scan_connected(self.target);self.assertEqual(Path(items[0]['source']),archive)
            sk.apply([sk.prepare(self.target,'1007',items)],self.root/'custom-backup')
            self.assertEqual(installed.read_bytes(),before)
            self.assertEqual(archive.read_bytes(),before)
    def test_drache_backup_collision_does_not_remove_installed_file(self):
        sk.apply([sk.prepare(self.target,'1007',[self.item])],self.backup)
        archive=sk.disabled_archive('1007')/self.source.name;archive.parent.mkdir(parents=True);archive.write_bytes(b'previous backup')
        with self.assertRaises(ValueError):sk.apply([sk.prepare(self.target,'1007',[self.item],True)],self.backup)
        self.assertEqual((self.target/self.source.name).read_bytes(),self.source.read_bytes())
        self.assertEqual(archive.read_bytes(),b'previous backup')

if __name__=='__main__':unittest.main()
