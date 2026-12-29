"""Local, read-only checks. Use temporary roots for all write paths."""
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import studio as s
import studio_save as backend
import card_mode
from PIL import Image


class StudioCatalog(unittest.TestCase):
    def test_choice(self):
        with TemporaryDirectory() as tmp:
            steam, epic = [Path(tmp)/folder/'ShadowverseWB_Data/Persistent/dat' for folder in ('Steam','Epic')]
            for dat in (steam, epic):
                dat.mkdir(parents=True)
            prefs = dict(game_install_directory=str(epic.parents[2]), auto_game_installation=True)
            with patch.dict(os.environ, WB_STUDIO_GAME=str(steam)):
                self.assertEqual(s._configured_dat(prefs), steam.resolve())
            with patch.dict(os.environ, WB_STUDIO_GAME=''):
                with patch.object(s.wf,'startup_installation',return_value=('',str(steam),True)) as auto:
                    self.assertEqual(s._configured_dat(prefs), epic.resolve())
                    with self.assertRaises(ValueError):
                        s._configured_dat(dict(game_install_directory=str(Path(tmp)/'missing')))
                    auto.assert_not_called()
                    self.assertEqual(s._configured_dat({}), steam.resolve())

    def test_backup(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            target, saved = root/'bundle', root/'001.before'
            target.write_bytes(b'altered')
            saved.write_bytes(b'correct')
            entry = dict(name='sample', hash=s._content_id(hashlib.md5(b'correct').digest()), size=7)
            cat = SimpleNamespace(dat=root/'Steam', path=lambda _:target)
            prefs = dict(backup_directory=str(root))
            with patch.object(s,'_preferences',return_value=prefs):
                for source in ('Epic','Steam'):
                    record = dict(dat=str(root/source), plans=[dict(stable_name='sample',target=str(target),backup=str(saved))])
                    (root/'session.json').write_text(json.dumps(record))
                    if source=='Epic':
                        with self.assertRaises(ValueError):
                            s._verified_from(cat,entry)
                    else:
                        self.assertEqual(s._verified_from(cat,entry),b'correct')
                saved.write_bytes(b'changed')
                with self.assertRaises(ValueError):
                    s._verified_from(cat,entry)
                self.assertEqual(target.read_bytes(),b'altered')

    def test_limits(self):
        for rig,w,h,accepted in [(True,8192,8192,True),(True,8193,1,False),(True,1,8193,False),
                                 (True,7268,7268,True),(False,7268,7268,False),(False,8000,4000,True)]:
            image=SimpleNamespace(format='PNG',size=(w,h),width=w,height=h)
            if accepted:backend._check_size(image,rig)
            else:
                with self.assertRaises(ValueError):backend._check_size(image,rig)

    def test_identical_storage_orientation(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'test.png'
            image=Image.effect_noise((147,515),52).convert('RGBA')
            image.save(path)
            before=image.tobytes()
            for fmt in (10,12,25):
                size=37*129*(8 if fmt==10 else 16)
                tex=SimpleNamespace(m_Width=147,m_Height=515,m_TextureFormat=fmt,m_MipCount=1,
                                    get_image_data=lambda:range(size))
                self.assertEqual(backend._large_rig_blocks(image,tex),card_mode.encode(path,tex))
                self.assertEqual(image.tobytes(),before)

    def test_empty_container(self):
        entry={'name':'A'}
        cat=SimpleNamespace(resolve=lambda _:entry)
        with patch.object(backend.core,'objects',return_value={}):
            with self.assertRaisesRegex(ValueError,'미리보기'):
                backend._bundle(dict(name='A',resource='A',kind='class'),None,None,{},
                                lambda r,with_entry: (None,entry),cat)


if __name__=='__main__':
    unittest.main()
