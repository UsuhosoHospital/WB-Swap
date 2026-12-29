"""Native motion persistence. Opt-in test reads existing local assets, output in temp only."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import studio as st
import studio_save as storage


class NativeSaveTests(unittest.TestCase):
    def test_boundaries(self):
        atlas = 'test.png\nsize:16,32\nfilter:Linear,Linear\nregion\nbounds:8,16,16,8\nrotate:270'
        def check(text):
            storage._check_atlas('test', {'test.atlas':text.encode()}, (16,32))
        check(atlas)
        check(atlas.replace('270', '90'))
        check(atlas.replace('bounds:8,16,16,8', 'xy:8,16\nsize:16,8'))
        for old, new in [('test.png','other.png'), ('16,32','16,30'), ('270','180'),
                         ('8,16,16,8','9,16,16,8'), ('8,16,16,8','8,16,16,0')]:
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                check(atlas.replace(old, new))

    def test_source_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(storage,'ROOT',Path(tmp)):
            row = dict(resource='Prefabs/LeaderSkin/class_1601')
            def resolve(**kw):
                return storage._rig_source('1601', kw, row, {'variants':[]}, {})
            self.assertIsNone(resolve(origin='원본',sourceRevision=''))
            self.assertIsNone(resolve(origin='직접 선택'))
            with self.assertRaisesRegex(ValueError, '변경'):
                resolve(origin='1+2',sourceRevision='a'*32)
            with self.assertRaisesRegex(ValueError, '없습니다'):
                resolve(origin='1+2',sourceRevision='')

    @unittest.skipUnless(os.environ.get('WB_TEST_NATIVE_SAVE'), 'requires local fixtures')
    def test_native_sidecars(self):
        # Edit one compressed block in memory to exercise real Unity serialization
        # independently of the large-image encoder (covered by studio_catalog_test).
        def edit(env, tex, image, dest, rig):
            self.assertTrue(rig)
            self.assertFalse(tex.m_StreamData.size)
            orig = tex.get_image_data()
            tex.image_data = bytes([orig[0] ^ 1]) + orig[1:]
            tex.save()
            return tex.image_data

        def sidecars(env):
            return storage._extras(st.core.objects(env, 'Texture2D'),
                                   st.core.objects(env, 'TextAsset'), name)

        cat = st.catalog()
        with tempfile.TemporaryDirectory() as tmp, patch.object(storage, 'ROOT', Path(tmp)):
            for lid in os.environ['WB_TEST_NATIVE_SAVE'].split(','):
                name = 'class_' + lid
                row = dict(resource='Prefabs/LeaderSkin/'+name, name=name, kind='class')
                native = storage._rig_source(lid, {'origin':'1+2','sourceRevision':''}, row, {}, {})
                item, raw, _ = native
                def load(content):
                    return st.core.load_bundle(content, bytes.fromhex(item['base']), item['key'])
                src = load(raw)
                before = sidecars(src)
                self.assertTrue(before[0])
                tex = st.core.objects(src,'Texture2D')[name]
                dims = SimpleNamespace(size=(tex.m_Width, tex.m_Height))
                scripts = st.core.objects(src, 'TextAsset')
                files = {name+ext:st.core.script_bytes(scripts[name+ext]) for ext in ('.atlas','.skel')}
                del tex, scripts, src
                target = Path(tmp)/'probe.bundle'
                bad = dict(files)
                bad[name+'.skel'] += b'!'
                with self.assertRaisesRegex(ValueError, '동작이 변경'):
                    storage._bundle(row,dims,target,bad,None,cat,native)
                with patch.object(storage, '_encode', edit):
                    storage._bundle(row,dims,target,files,None,cat,native)
                changed = target.read_bytes()
                self.assertNotEqual(st.core.digest(raw), st.core.digest(changed))
                self.assertEqual(before, sidecars(load(changed)))
                self.assertEqual(Path(item['source']).read_bytes(), raw)
                print(lid, 'verified', len(before[0]), 'extra textures and', len(before[1]), 'extra scripts')


if __name__ == '__main__':
    unittest.main()
