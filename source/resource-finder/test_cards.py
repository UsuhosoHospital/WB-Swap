import unittest,tempfile
from pathlib import Path
from unittest.mock import patch
import core,card_dds as cards,specialk_mods as sk,wb_workflow as wf

class Cards(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)/'mods';self.src=self.base/cards.FOLDER
        self.src.mkdir(parents=True)
        self.back=self.base.parent/'backups';self.dst=self.base.parent/'textures'
        self.enterContext(patch.object(core,'HOME',self.base.parent/'data'))
        self.enterContext(patch.object(core,'guard_game_closed'))
    def run_apply(self):
        return wf.apply_enabled(None,None,[],set(),{},{},self.back,dds_root=self.dst,card_base=self.base)['cards']
    def test_mixed_pack_uses_one_leader_and_does_not_copy_disabled_dds(self):
        from PIL import Image
        import json
        assets=self.base.parent/'assets';assets.mkdir()
        (assets/'leaders.json').write_bytes((sk.leader_ui.ASSETS/'leaders.json').read_bytes())
        skin=self.src/'nanaba'/'abc12345.dds';skin.parent.mkdir()
        Image.new('RGBA',(32,32),'gold').save(skin)
        sha=core.digest(skin.read_bytes())
        (assets/'dds-known-files.json').write_text(json.dumps({'ABC12345.dds':dict(leader_id='1007',sha256=sha)}))
        other=self.src/'00000001.dds';other.write_bytes(b'card')
        with patch.object(sk.leader_ui,'ASSETS',assets):
            items=sk.scan_connected('',mod=self.base)
            self.assertEqual([i['leader_id'] for i in items],['1007'])
            self.assertEqual(list(cards.sources(self.base)),[other.name])
            sk.apply([sk.prepare(self.dst,'1007',items)],self.back)
            self.assertEqual(len(sk.scan_connected(self.dst,mod=self.base)),1)
            sk.apply([sk.prepare(self.dst,'1007',items,True)],self.back)
            self.run_apply()
            self.assertFalse((self.dst/skin.name).exists())
            self.assertTrue((self.dst/other.name).exists())
            self.assertTrue(skin.exists())
            self.assertEqual(len(sk.scan_connected('',mod=self.base)),1)
    def test_filename_alone_is_not_ownership(self):
        fake=self.src/'0BAF5856.dds';fake.write_bytes(b'not the same texture')
        self.assertEqual(sk.scan_connected('',mod=self.base),[])
        self.assertIn(fake.name.casefold(),cards.sources(self.base))
    def test_threshold(self):
        for i in range(99):(self.src/f'{i}.dds').write_bytes(b'DDS '+bytes([i]))
        self.assertFalse(self.run_apply()['active'])
        (self.dst/'other.dds').write_bytes(b'other')
        (self.src/'card.DDS').write_bytes(b'DDS added')
        self.assertFalse(cards.installed(self.base,self.dst))
        self.assertEqual(self.run_apply(),dict(copied=1,total=100,active=True))
        self.assertTrue(cards.installed(self.base,self.dst))
        self.assertEqual(self.run_apply()['copied'],0)
        (self.dst/'card.DDS').write_bytes(b'DDS wrong')
        self.assertFalse(cards.installed(self.base,self.dst))
    def test_isolation(self):
        sub=self.src/'nested';sub.mkdir()
        (sub/'card.dds').write_bytes(b'DDS test')
        (sub/'notes.txt').write_text('ignore')
        self.assertEqual(sk.scan(self.base),[])
        self.run_apply()
        self.assertEqual([p.name for p in self.dst.iterdir()],['card.dds'])
        (sub/'card.dds').unlink()
        self.assertTrue((self.dst/'card.dds').exists())
    def test_collision(self):
        (self.src/'card.dds').write_bytes(b'data')
        with self.assertRaises(ValueError):cards.prepare(self.base,self.dst,['CARD.DDS'])
        (self.src/'sub').mkdir()
        (self.src/'sub/card.dds').write_bytes(b'other')
        with self.assertRaises(ValueError):self.run_apply()
    def test_backup(self):
        (self.src/'card.dds').write_bytes(b'new')
        self.dst.mkdir();(self.dst/'card.dds').write_bytes(b'old')
        self.run_apply()
        self.assertEqual(next(self.back.rglob('card.dds')).read_bytes(),b'old')
    def test_unconfigured(self):
        (self.src/'card.dds').write_bytes(b'data')
        with self.assertRaises(ValueError):cards.prepare(self.base,'',[])
