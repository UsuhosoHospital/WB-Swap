import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import wb_workflow as workflow


class StartupInstallationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.client = self.root / 'Steam'
        self.library = self.root / '외부 라이브러리'
        self.steam = self.library / 'steamapps/common/ShadowverseWB'
        self.epic = self.root / 'custom/ShadowverseWorldsBeyONv4y'
        self.vdf = self.client / 'steamapps/libraryfolders.vdf'
        self.vdf.parent.mkdir(parents=True)
        self.vdf.write_text('"path" ' + json.dumps(str(self.library), ensure_ascii=False), encoding='utf8')
        self.item = self.root / 'Epic/EpicGamesLauncher/Data/Manifests/game.item'
        self.item.parent.mkdir(parents=True)
        self.item.write_text(json.dumps({'InstallLocation': str(self.epic)}), encoding='utf8')
        for mock in (patch.object(workflow, '_fixed_drives', return_value=[self.root]),
                     patch.object(workflow, '_steam_roots', return_value=[self.client]),
                     patch.dict(os.environ, {'ProgramData': str(self.root), 'ProgramFiles': str(self.root),
                                             'ProgramFiles(x86)': str(self.root)})):
            mock.start()
            self.addCleanup(mock.stop)

    def install(self, folder):
        dat = folder / 'ShadowverseWB_Data/Persistent/dat'
        dat.mkdir(parents=True)
        (folder / 'ShadowverseWB.exe').touch()
        return dat

    def test_steam_first_and_recheck_previous_auto_selection(self):
        epic_dat = self.install(self.epic)
        self.assertEqual(workflow.detect_game_installation(), (self.epic, epic_dat))
        steam_dat = self.install(self.steam)
        prefs = dict(game_install_directory=str(self.epic), auto_game_installation=True)
        with patch.object(workflow, '_epic_games', side_effect=AssertionError):
            self.assertEqual(workflow.startup_installation({}), (str(self.steam), str(steam_dat), True))
            self.assertEqual(workflow.startup_installation(prefs), (str(self.steam), str(steam_dat), True))

    def test_manual_epic_choice_overrides_steam(self):
        self.install(self.steam)
        dat = self.install(self.epic)
        for key in ('game_install_directory', 'steam_library_directory'):
            self.assertEqual(workflow.startup_installation({key: str(self.epic)}),
                             (str(self.epic), str(dat), False))

    def test_stale_steam_folder_and_no_game(self):
        self.install(self.steam)
        (self.steam / 'ShadowverseWB.exe').unlink()
        self.assertEqual(workflow.startup_installation({}), ('', '', False))
        dat = self.install(self.epic)
        self.assertEqual(workflow.detect_game_installation(), (self.epic, dat))

    def test_epic_launcher_db_and_bad_manifest(self):
        self.item.write_text('broken')
        db = self.root / 'Epic/UnrealEngineLauncher/LauncherInstalled.dat'
        db.parent.mkdir()
        db.write_text(json.dumps({'InstallationList': [{'InstallLocation': str(self.epic)}]}))
        dat = self.install(self.epic)
        self.assertEqual(workflow.detect_game_installation(), (self.epic, dat))

    def test_standard_epic_location_without_metadata(self):
        self.item.write_text('broken')
        game = self.root / 'Games/Epic Games/Library/ShadowverseWorldsBeyONv4y'
        dat = self.install(game)
        self.assertEqual(workflow.detect_game_installation(), (game, dat))
