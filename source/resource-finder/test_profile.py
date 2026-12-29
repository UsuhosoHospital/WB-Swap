import os, tempfile, unittest
from pathlib import Path
from unittest.mock import patch, Mock
import core, card_mode, portable_import as pi, wb_workflow as wf

class Profile(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.dat=self.root/'ShadowverseWB_Data/Persistent/dat'
        self.dat.mkdir(parents=True)
        self.old=self.root/'WB_Swap_v0.8.5'
        self.old.mkdir()
        (self.old/'WB_Swap_v0.8.5.exe').touch()
        self.values=dict(hide_male_animals=False,show_unowned=True,color_unowned=True,
             selected_mod_slots={'1605':1},disabled=['1227'],leader_mod_folders={'1605':[str(self.root)]},
             mod_bundle_directory=str(self.root),backup_directory=str(self.old/'data/backups'))
    def test_mirror(self):
        wf.mirror_preferences(self.dat,dict(self.values,sessions={'a':'b'}))
        self.assertEqual(wf.load_preferences(self.dat,{},self.root/'missing'),self.values)
        wf.bundle_record(self.dat).with_name('app-settings.json').write_text('{')
        self.assertEqual(wf.load_preferences(self.dat,{},self.root/'missing'),{})
    def test_upgrade(self):
        old=self.old
        backup=old/'data/backups/example/001.before'
        backup.parent.mkdir(parents=True)
        backup.write_bytes(b'original')
        session=backup.parent/'session.json'
        core.write_json(session,dict(plans=[dict(backup=str(backup),before_sha=core.digest(b'original'))]))
        prefs=dict(self.values,resolved_game_dat_directory=str(self.dat),sessions={'1605':str(session)})
        core.write_json(old/pi.PREF,prefs)
        custom=old/'data/cards/custom/abc.dds'
        custom.parent.mkdir(parents=True)
        custom.write_bytes(b'custom')
        core.write_json(old/'data/cards/disabled.json',['abc'])
        with patch.dict(os.environ,LOCALAPPDATA=str(self.root/'user')),patch.object(pi,'offer'),patch.object(wf,'startup_installation',return_value=('',self.dat,True)),patch.object(pi,'run_import',side_effect=lambda root,*args: pi.copy_portable(*args)) as copy:
            new=pi.shared_storage(Mock(),self.root/'new')
            self.assertEqual(pi.read(old/pi.PREF),prefs)
            old.rename(self.root/'retired')
            self.assertEqual(new,pi.shared_storage(Mock(),self.root/'newer'))
            self.assertEqual(copy.call_count,1)
            result=pi.read(new/pi.PREF)
            self.assertEqual(Path(result['backup_directory']),new/'data/backups')
            rec=pi.read(Path(result['sessions']['1605']))
            self.assertEqual(Path(rec['plans'][0]['backup']).read_bytes(),b'original')
            self.assertEqual((new/'data/cards/custom/abc.dds').read_bytes(),b'custom')
            self.assertEqual(pi.read(new/'data/cards/disabled.json'),['abc'])
    def test_external(self):
        external=self.root/'external'
        external.mkdir()
        core.write_json(self.old/pi.PREF,dict(self.values,backup_directory=str(external)))
        new=self.root/'new'
        new.mkdir()
        pi.copy_portable(self.old,new,pi.inventory(self.old,new))
        self.assertEqual(pi.read(new/pi.PREF)['backup_directory'],str(external))
    def test_cards(self):
        lib=card_mode.Library.__new__(card_mode.Library)
        lib.home=self.root/'cards'
        lib.off=set()
        lib.disabled_mirror=self.dat.parent/'.wb-swap/cards-disabled.json'
        lib.set_enabled({'abc'},False)
        self.assertEqual(card_mode.load_disabled(lib.disabled_mirror),{'abc'})
        lib.set_enabled({'abc'},True)
        self.assertEqual(pi.read(lib.disabled_mirror),[])
