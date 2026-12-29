import unittest,tempfile,json
from pathlib import Path
from unittest.mock import patch
import core

class SwapTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=core.HOME/'tmp');self.root=Path(self.temp.name)
        self.dat=self.root/'dat';self.dat.mkdir();self.manifest=self.root/'manifest';self.manifest.write_bytes(b'patch-one')
        self.name='Prefabs/LeaderSkin/class_1224';self.hash='A'*26;self.oldhash='B'*26
        self.entry=dict(name=self.name,hash=self.hash,category='All',key=123)
        self.cat=core.Catalog(self.dat,self.manifest,[self.entry],{'1224':'루미오르'})
        self.target=self.cat.path(self.entry);self.target.parent.mkdir();self.target.write_bytes(b'installed-before')
        self.stage=self.root/'stage';self.stage.write_bytes(b'mod-after')
        self.plan=dict(status='적용 준비 완료',stable_name=self.name,target=str(self.target),staged=str(self.stage),before_sha=core.digest(self.target.read_bytes()),after_sha=core.digest(self.stage.read_bytes()))
        self.guard=patch('core.guard_game_closed');self.guard.start()
    def tearDown(self):self.guard.stop();self.temp.cleanup()
    def test_stable_name_finds_changed_hash_after_patch(self):
        other=dict(self.entry,hash='C'*26)
        latest=core.Catalog(self.dat,self.manifest,[other],self.cat.labels)
        self.assertNotEqual(latest.path(latest.resolve(self.name)),self.target)
        self.assertEqual(latest.leader(self.name),('1224','루미오르'))
    def test_apply_then_restore_is_byte_exact(self):
        record=core.apply_plan(self.cat,[self.plan],self.root/'backups')
        self.assertEqual(self.target.read_bytes(),b'mod-after')
        core.restore(self.cat,record);self.assertEqual(self.target.read_bytes(),b'installed-before')
    def test_unreferenced_old_mod_is_removed_after_success_and_restored(self):
        old=self.cat.path({'hash':self.oldhash});old.parent.mkdir();old.write_bytes(b'old-mod')
        self.plan['cleanup']=dict(path=str(old),hash=self.oldhash,sha=core.digest(b'old-mod'))
        record=core.apply_plan(self.cat,[self.plan],self.root/'backups');self.assertFalse(old.exists())
        core.restore(self.cat,record);self.assertEqual(old.read_bytes(),b'old-mod')
        self.assertEqual(self.target.read_bytes(),b'installed-before')
    def test_referenced_old_file_is_never_deleted(self):
        self.cat.byhash[self.oldhash]=dict(hash=self.oldhash)
        old=self.cat.path({'hash':self.oldhash});old.parent.mkdir();old.write_bytes(b'old-mod')
        self.plan['cleanup']=dict(path=str(old),hash=self.oldhash,sha=core.digest(b'old-mod'))
        with self.assertRaises(ValueError):core.apply_plan(self.cat,[self.plan],self.root/'backups')
        self.assertEqual(old.read_bytes(),b'old-mod');self.assertEqual(self.target.read_bytes(),b'installed-before')
    def test_changed_install_or_stage_aborts_before_write(self):
        self.stage.write_bytes(b'changed')
        with self.assertRaises(ValueError):core.apply_plan(self.cat,[self.plan],self.root/'backups')
        self.assertEqual(self.target.read_bytes(),b'installed-before')
        self.stage.write_bytes(b'mod-after');self.target.write_bytes(b'other-user-change')
        with self.assertRaises(ValueError):core.apply_plan(self.cat,[self.plan],self.root/'backups')
    def test_patch_change_aborts_before_write(self):
        self.manifest.write_bytes(b'patch-two')
        with self.assertRaises(ValueError):core.apply_plan(self.cat,[self.plan],self.root/'backups')
        self.assertEqual(self.target.read_bytes(),b'installed-before')
    def test_restore_refuses_to_overwrite_another_mod(self):
        record=core.apply_plan(self.cat,[self.plan],self.root/'backups');self.target.write_bytes(b'another-mod')
        with self.assertRaises(ValueError):core.restore(self.cat,record)
        self.assertEqual(self.target.read_bytes(),b'another-mod')
    def test_restore_refuses_other_patch(self):
        record=core.apply_plan(self.cat,[self.plan],self.root/'backups')
        self.manifest.write_bytes(b'patch-two');latest=core.Catalog(self.dat,self.manifest,[self.entry])
        with self.assertRaises(ValueError):core.restore(latest,record)
    def test_cleanup_alone_works(self):
        old=self.cat.path({'hash':self.oldhash});old.parent.mkdir();old.write_bytes(b'old-mod')
        plan=dict(status='이미 적용됨',cleanup=dict(path=str(old),hash=self.oldhash,sha=core.digest(b'old-mod')))
        record=core.apply_plan(self.cat,[plan],self.root/'backups');self.assertFalse(old.exists())
        core.restore(self.cat,record);self.assertEqual(old.read_bytes(),b'old-mod')
    def test_old_path_escape_is_rejected(self):
        with self.assertRaises(ValueError):self.cat.path({'hash':'../../outside'})
    def test_ambiguous_target_is_rejected(self):
        other=dict(self.entry,hash='C'*26);cat=core.Catalog(self.dat,self.manifest,[self.entry,other])
        with self.assertRaises(ValueError):cat.resolve(self.name)
    def test_backup_corruption_is_rejected(self):
        record=core.apply_plan(self.cat,[self.plan],self.root/'backups')
        data=json.loads(record.read_text(encoding='utf-8'));Path(data['plans'][0]['backup']).write_bytes(b'corrupt')
        with self.assertRaises(ValueError):core.restore(self.cat,record)
        self.assertEqual(self.target.read_bytes(),b'mod-after')

if __name__=='__main__':
    (core.HOME/'tmp').mkdir(parents=True,exist_ok=True);unittest.main()
