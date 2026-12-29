import unittest,runpy,sys,tempfile
from pathlib import Path
from unittest.mock import patch
import core

class PortableTests(unittest.TestCase):
    def test_frozen_storage_follows_executable_on_another_path(self):
        with tempfile.TemporaryDirectory(dir=core.HOME/'tmp') as tmp:
            exe=Path(tmp)/'다른 폴더 공백'/'WB_Swap.exe'
            with patch.object(sys,'frozen',True,create=True),patch.object(sys,'executable',str(exe)):
                module=runpy.run_path(str(Path(core.__file__)))
            self.assertEqual(module['APP_DIR'],exe.parent.resolve())
            self.assertEqual(module['HOME'],exe.parent.resolve()/'data')
    def test_game_and_mod_defaults_are_unconfigured(self):
        self.assertEqual(core.DEFAULT_DAT,'');self.assertEqual(core.DEFAULT_MOD,'')
    def test_runtime_sources_contain_no_developer_drive_paths(self):
        for name in ('core.py','app.py','wb_workflow.py','leader_ui.py'):
            text=(Path(core.__file__).parent/name).read_text(encoding='utf-8')
            self.assertNotIn('D' + ':\\',text);self.assertNotIn('E' + ':\\',text)

if __name__=='__main__':unittest.main()
