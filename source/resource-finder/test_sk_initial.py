import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import core  # Load bundled dependencies before importing Special K.
import specialk_mods as sk
import sk_picker


class SpecialKDiscoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.base = self.home/'AppData/Local/Programs/Special K'
        self.profile = self.base/'Profiles'/sk.PROFILE
        self.target = self.profile/'SK_Res/inject/textures'
        self.old_user = self.home/'이전 사용자'
        env = dict(LOCALAPPDATA=str(self.home/'AppData/Local'), OneDrive=str(self.home/'OneDrive'),
                   PROGRAMFILES=str(self.home/'Program Files'), **{'PROGRAMFILES(X86)': ''})
        for change in (patch.dict(os.environ, env), patch.object(Path, 'home', return_value=self.home),
                       patch.object(Path, 'iterdir', return_value=[self.old_user])):
            change.start()
            self.addCleanup(change.stop)

    def test_no_profile_ignores_other_games_and_missing_folders(self):
        (self.base/'Profiles/other/SK_Res/inject/textures').mkdir(parents=True)
        self.assertEqual(sk.discover(), [])
        for value in (None, 0, [], '', 'textures', self.home.anchor, self.target):
            with self.subTest(value=value):
                self.assertIsNone(sk.saved_texture_root(value))

    def test_profile_without_textures_round_trips_without_creating_directories(self):
        self.profile.mkdir(parents=True)
        for selected in (self.base, self.profile.parent, self.profile,
                         self.target.parent.parent, self.target.parent, self.target):
            selected.mkdir(exist_ok=True)
            with self.subTest(selected=selected):
                self.assertEqual(sk.texture_root(selected), self.target)
                self.assertEqual(sk.saved_texture_root(str(self.target)), self.target)
                self.assertEqual(sk.discover(), [self.target])
                self.assertEqual(self.target.exists(), selected == self.target)

    def test_saved_custom_folder_is_preserved_even_when_standard_profile_exists(self):
        self.profile.mkdir(parents=True)
        custom = self.home/'사용자가 지정한 DDS'
        custom.mkdir()
        self.assertEqual(sk.saved_texture_root(str(custom)), custom)
        self.assertIsNone(sk.saved_texture_root(custom/'textures'))
        custom.rmdir()
        self.assertIsNone(sk.saved_texture_root(custom))

    def test_blocked_path_is_invalid_for_search_and_manual_selection(self):
        for blocked in (self.target.parent.parent, self.target.parent, self.target):
            with self.subTest(blocked=blocked):
                blocked.parent.mkdir(parents=True, exist_ok=True)
                blocked.write_bytes(b'keep')
                self.assertEqual(sk.discover(), [])
                self.assertIsNone(sk.saved_texture_root(str(self.target)))
                with self.assertRaises(ValueError):
                    sk.texture_root(self.base)
                self.assertEqual(blocked.read_bytes(), b'keep')
                blocked.unlink()

    def test_inaccessible_windows_old_does_not_hide_other_results(self):
        self.profile.mkdir(parents=True)
        with patch.object(Path, 'iterdir', side_effect=PermissionError):
            self.assertEqual(sk.discover(), [self.target])

    def test_distinct_profiles_and_overlapping_search_locations(self):
        cloud = self.home/'OneDrive/Documents/My Mods/SpecialK'/sk.PROFILE
        old = self.old_user/'AppData/Local/Programs/Special K/Profiles'/sk.PROFILE
        profiles = [self.profile, self.base/sk.PROFILE, cloud, old]
        for profile in profiles:
            profile.mkdir(parents=True)
        self.assertEqual(sk.discover(), [p/'SK_Res/inject/textures' for p in profiles])


class SpecialKPickerTests(unittest.TestCase):
    def test_empty_or_single_distinct_result_needs_no_dialog(self):
        path = Path('example/textures')
        with patch.object(sk_picker.tk, 'Toplevel') as window:
            self.assertIsNone(sk_picker.choose(None, []))
            self.assertEqual(sk_picker.choose(None, [path, str(path)]), path)
            window.assert_not_called()

    def test_selection_and_cancellation_without_opening_a_window(self):
        paths = [Path('첫 번째/textures'), Path('두 번째/textures')]
        for action in ('<Return>', '<Double-Button-1>', '<Escape>', 'close'):
            with self.subTest(action=action), patch.object(sk_picker, 'tk') as tk, patch.object(sk_picker, 'ttk'):
                parent = Mock()
                choices = tk.Listbox.return_value
                choices.curselection.return_value = (0,)
                dialog = tk.Toplevel.return_value

                def respond(window):
                    self.assertIs(window, dialog)
                    if action == 'close':
                        dialog.destroy()
                    else:
                        handlers = dict(call.args for call in choices.bind.call_args_list + dialog.bind.call_args_list)
                        handlers[action](None)

                parent.wait_window.side_effect = respond
                result = sk_picker.choose(parent, paths, current=str(paths[1]))
                choices.selection_set.assert_called_once_with(1)
                self.assertEqual([c.args[1] for c in choices.insert.call_args_list], list(map(str, paths)))
                self.assertEqual(result, None if action in ('<Escape>', 'close') else paths[0])
                dialog.destroy.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
