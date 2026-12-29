"""Deletion and journal integration. All editable data is created in a temporary folder."""
import tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import studio as st
import studio_save as backend
import studio_recycle


class DeleteTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.mods = Path(temp.name) / 'mods'
        self.mods.mkdir()
        self.bin = self.mods.parent / 'test-bin'
        self.enterContext(patch.object(studio_recycle, 'recycle', self.fake_recycle))
        self.root = self.mods / '.wb-swap/leader-studio'
        override = patch.object(backend, 'ROOT', self.root)
        override.start()
        self.addCleanup(override.stop)
        self.folder = self.root / '1605/2'
        self.rev = 'f' * 32
        self.pack = self.folder / self.rev
        self.pack.mkdir(parents=True)
        st.core.write_json(self.folder / 'current.json', dict(revision=self.rev))
        self.variants = [dict(folder='',items=[]),dict(folder=str(self.mods),items=[])]
        self.files = []
        for i in range(2):
            f = self.mods / f'mod-{i}'
            f.write_bytes(b'UnityFS\0'+bytes([i]))
            self.files.append(f)
            self.variants[1]['items'].append(dict(source=str(f),leader_id='1605',stable_name=f'UI/1605_{i}',
                source_sha=st.core.digest(f.read_bytes()),status='분류 완료'))
        self.neighbor = self.mods / 'other-leader'
        self.neighbor.write_bytes(b'unrelated')
        self.token = backend.delete_token('1605',2,self.variants,self.rev)

    def delete(self):
        backend.delete_mod('1605',2,self.variants,self.rev,self.token)

    def intact(self):
        self.assertEqual(backend.versions('1605'), {2:self.rev})
        self.assertTrue(all(f.exists() for f in self.files))
        self.assertFalse((self.folder/'change.json').exists())

    def test_overlay_and_package(self):
        self.delete()
        self.assertEqual(backend.versions('1605'), {})
        self.assertFalse(self.pack.exists())
        self.assertEqual(self.neighbor.read_bytes(),b'unrelated')
        changes, errors = st.core.studio_changes(None,self.mods,{},[])
        self.assertFalse(errors)
        token, rows, removed = changes['1605',2]
        self.assertEqual(rows,[])
        self.assertEqual(set(self.files),removed)
        self.assertEqual(st.core.studio_changes(None,self.mods,{('1605',2):token},[]),({},[]))
        for f in self.files:
            self.assertFalse(f.exists())
            self.assertEqual((self.bin/f.name).read_bytes()[:8],b'UnityFS\0')
        with self.assertRaises(ValueError):self.delete()

    def test_import_only(self):
        (self.folder/'current.json').unlink()
        token = backend.delete_token('1605',2,self.variants,'')
        backend.delete_mod('1605',2,self.variants,'',token)
        self.assertFalse(any(f.exists() for f in self.files))

    def test_saved_only(self):
        self.variants[1]['items'].clear()
        self.token = backend.delete_token('1605',2,self.variants,self.rev)
        self.delete()
        self.assertEqual(backend.versions('1605'),{})
        self.assertTrue(all(f.exists() for f in self.files))

    def test_stale_and_outside(self):
        with self.assertRaises(ValueError):backend.delete_mod('1605',2,self.variants,'',self.token)
        with self.assertRaises(ValueError):backend.delete_mod('1605',2,self.variants,self.rev,'bad token')
        self.files[-1].write_bytes(b'new content')
        with self.assertRaises(ValueError):self.delete()
        self.variants[1]['items'][0]['source']=str(self.mods.parent/'not-a-mod')
        with self.assertRaises(ValueError):self.delete()
        self.intact()

    def fake_recycle(self, paths):
        for src in paths:
            target = self.bin / src.relative_to(self.mods)
            target.parent.mkdir(exist_ok=True, parents=True)
            src.rename(target)
        return list(paths)

    def test_roll_back_move_or_notification_failure(self):
        def deny_second(paths):
            self.fake_recycle(paths[:1])
            raise PermissionError('locked')
        with patch.object(studio_recycle,'recycle',deny_second),self.assertRaises(ValueError):
            self.delete()
        self.intact()
        self.bin = self.mods.parent / 'next-bin'
        with patch.object(backend.os,'replace',side_effect=PermissionError),self.assertRaises(ValueError):
            self.delete()
        self.intact()
        self.assertFalse(list(self.folder.glob('rollback-*')))


if __name__ == '__main__':
    unittest.main()
