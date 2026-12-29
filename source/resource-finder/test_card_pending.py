"""Direct card edits, using a temporary catalog and tiny synthetic textures."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import card_mode as cm
import core


A, B, C = '123456780', '123456781', '123456790_front'


def texture(data):
    return SimpleNamespace(m_TextureFormat=10, m_Width=4, m_Height=4, m_MipCount=1,
                           get_image_data=lambda: data)


class PendingCards(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root/'cards'
        self.backup = self.root/'backup'
        self.mod = self.root/'mods'
        skins = self.mod/'dds_for_specialK'
        skins.mkdir(parents=True)
        self.original = {key: bytes([i])*8 for i, key in enumerate((A, B, C), 1)}
        for data in self.original.values():
            tex = texture(data)
            (skins/cm.dds_key(tex)).write_bytes(cm.dds(tex))
        self.cat = self.catalog('first')
        groups = [('card', 'pack', [A, B]), ('front', 'pack', [C, None])]
        for stub in (patch.object(core, 'guard_game_closed'),
                     patch.object(cm, 'metadata', return_value=groups),
                     patch.object(cm, 'unpack', side_effect=lambda path, _: (None, texture(path.read_bytes())))):
            stub.start()
            self.addCleanup(stub.stop)

    def catalog(self, name):
        root = self.root/name/'dat'
        root.mkdir(parents=True)
        manifest = root/'manifest'
        manifest.write_bytes(b'test')
        entries = [dict(name=cm.PREFIX+key, hash=letter*26, size=8)
                   for key, letter in zip(self.original, 'ABC')]
        cat = core.Catalog(root, manifest, entries)
        for key, entry in zip(self.original, entries):
            target = cat.path(entry)
            target.parent.mkdir()
            target.write_bytes(self.original[key])
        return cat

    def load(self, cat=None):
        return cm.Library(cat or self.cat, self.home, self.backup, self.mod)

    def install(self, *keys):
        plans = []
        for key in keys:
            name = cm.PREFIX+key
            target = self.cat.path(self.cat.resolve(name))
            stage = self.root/key
            stage.write_bytes(b'modified')
            plans.append(dict(status='적용 준비 완료', target=str(target), staged=str(stage),
                              stable_name=name, before_sha=core.digest(self.original[key]),
                              after_sha=core.digest(stage.read_bytes())))
        core.apply_plan(self.cat, plans, self.backup/'cards', compact=True)

    def test_only_real_toggles_survive_refresh_and_stay_per_installation(self):
        lib = self.load()
        self.assertEqual({s.key for s in lib.targets(None)}, {A, B, C})
        self.assertEqual(lib.changed_keys(), set())
        lib.set_enabled({A, B}, False)
        self.assertEqual(lib.changed_keys(), set())  # Both are still original.
        lib.set_enabled({B, C}, True)  # C was already enabled.
        self.assertEqual(self.load().changed_keys(), {B})
        self.assertEqual(self.load(self.catalog('second')).changed_keys(), set())
        lib = self.load()
        self.assertRegex(lib.pending_path.name, r'^pending-[0-9a-f]{16}\.json$')
        self.assertEqual(cm.read(lib.pending_path, []), [B])
        lib.toggle(B)
        self.assertEqual(self.load().changed_keys(), set())
        lib.toggle(B)
        self.assertEqual(self.load().changed_keys(), {B})

    def test_custom_drop_reactivates_and_verified_noops_clear_only_those_targets(self):
        lib = self.load()
        lib.toggle(A)
        for key in (A, C):
            lib.drop(key, lib.slots[key].skin)
        self.assertNotIn(A, lib.off)
        lib = self.load()
        self.assertEqual(lib.changed_keys(), {A, C})
        self.assertEqual(lib.apply(lib.targets({A})), (0, 0))
        self.assertEqual(self.load().changed_keys(), {C})
        lib.drop(A, lib.slots[A].skin)
        self.assertEqual(lib.changed_keys(), {A, C})
        self.assertEqual(lib.apply(lib.targets({A})), (0, 0))
        self.assertEqual(lib.skipped, 1)
        self.assertEqual(self.load().changed_keys(), {C})
        self.assertEqual(lib.apply(lib.targets(None)), (0, 0))
        self.assertEqual(self.load().changed_keys(), set())

    def test_direct_change_reads_only_its_files_even_with_a_warm_index(self):
        lib = self.load()
        self.assertEqual(lib.apply(lib.targets(None)), (0, 0))
        lib.toggle(A)
        lib.toggle(A)
        with patch.object(cm.card_dds, 'fingerprint', wraps=cm.card_dds.fingerprint) as verify:
            lib.apply(lib.targets(lib.changed_keys()))
            self.assertCountEqual([c.args[0] for c in verify.call_args_list],
                                  [lib.slots[A].target, lib.slots[A].skin])
            verify.reset_mock()
            lib.apply(lib.targets(None))
            self.assertEqual(verify.call_count, 6)
            self.assertEqual(lib.skipped, 3)

    def test_cancel_failure_and_selected_restore(self):
        self.install(A, B)
        lib = self.load()
        lib.set_enabled({A, B, C}, False)
        targets = lib.targets(lib.changed_keys())
        self.assertEqual({s.key for s in targets}, {A, B})
        self.assertEqual(self.load().changed_keys(), {A, B})  # Cancel before apply.
        with patch.object(core, 'apply_plan', side_effect=OSError('failed')), self.assertRaises(OSError):
            lib.apply(targets)
        self.assertEqual(self.load().changed_keys(), {A, B})
        self.assertEqual(lib.apply(lib.targets({A})), (1, 1))
        self.assertEqual(lib.slots[A].target.read_bytes(), self.original[A])
        lib = self.load()
        self.assertEqual(lib.changed_keys(), {B})
        lib.toggle(B)
        self.assertEqual(lib.apply(lib.targets({B}, restore=True), restore=True), (1, 1))
        self.assertEqual(self.load().changed_keys(), set())

    def test_missing_source_hidden_until_available_and_failed_batch_preserves_noop(self):
        lib = self.load()
        lib.set_enabled({A, B}, False)
        lib.set_enabled({A, B}, True)
        path = lib.slots[B].skin
        moved = path.rename(self.root/'absent.dds')
        self.assertEqual(self.load().changed_keys(), {A})
        moved.rename(path)
        lib = self.load()
        self.assertEqual(lib.changed_keys(), {A, B})
        lib.slots[B].target.write_bytes(b'external')
        with self.assertRaisesRegex(ValueError, '파일 변경'):
            lib.apply(lib.targets(lib.changed_keys()))
        self.assertEqual(self.load().changed_keys(), {A, B})

    def test_failed_publication_preserves_prior_pending_keys(self):
        lib = self.load()
        lib.set_enabled({A, B}, False)
        lib.toggle(A)
        replace = cm.os.replace

        def fail(src, dst):
            if Path(dst) in (self.home/'disabled.json', lib.custom/(C+'.dds')):
                raise OSError('failed')
            return replace(src, dst)

        with patch.object(cm.os, 'replace', side_effect=fail):
            with self.assertRaises(OSError):
                lib.toggle(B)
            with self.assertRaises(OSError):
                lib.drop(C, lib.slots[C].skin)
        self.assertEqual(lib.off, {B})
        self.assertEqual(lib.changed_keys(), {A})
        self.assertEqual(self.load().changed_keys(), {A})
        self.assertFalse((lib.custom/(C+'.dds')).exists())

    def test_failed_reactivation_rolls_back_first_drop_and_existing_override(self):
        lib = self.load()
        lib.drop(A, lib.slots[A].skin)
        lib.set_enabled({A, B}, False)
        before = lib.slots[A].skin.read_bytes()
        old_b = lib.slots[B].skin
        lib.history_matches.add(B)
        write = core.write_json

        def fail(path, value):
            if path == lib.home/'disabled.json':
                raise PermissionError('locked')
            return write(path, value)

        with patch.object(core, 'write_json', side_effect=fail):
            for key in (A, B):
                with self.assertRaises(PermissionError):
                    lib.drop(key, lib.slots[C].skin)
        self.assertEqual(lib.slots[A].skin.read_bytes(), before)
        self.assertEqual(lib.slots[B].skin, old_b)
        self.assertIn(B, lib.history_matches)
        self.assertFalse((lib.custom/(B+'.dds')).exists())
        fresh = self.load()
        self.assertEqual(fresh.off, {A, B})
        self.assertEqual(fresh._pending, set())

    def test_failed_queue_clear_warns_and_can_be_retried(self):
        lib = self.load()
        lib.toggle(A)
        lib.toggle(A)
        write = core.write_json
        messages = []

        def fail(path, value):
            if path == lib.pending_path:
                raise OSError('locked')
            return write(path, value)

        with patch.object(core, 'write_json', side_effect=fail):
            self.assertEqual(lib.apply(lib.targets({A}), log=messages.append), (0, 0))
        self.assertIn(str(lib.pending_path), lib.index.warnings)
        self.assertTrue(any('locked' in line for line in messages))
        lib = self.load()
        self.assertEqual(lib.changed_keys(), {A})
        self.assertEqual(lib.apply(lib.targets(lib.changed_keys())), (0, 0))
        self.assertEqual(self.load().changed_keys(), set())


if __name__ == '__main__':
    unittest.main()
