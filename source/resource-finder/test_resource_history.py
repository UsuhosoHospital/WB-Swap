import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import core
import card_mode
import resource_history as history


class ResourceHistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.dat = self.home/'게임/Persistent/dat'
        self.mod = self.home/'번들'
        self.dat.mkdir(parents=True)
        self.mod.mkdir()
        self.name = 'Prefabs/LeaderSkin/vs_1224'
        self.logs = []
        self.old = self.scan('A')
        self.current = self.scan('B')
        self.folders = history.roots(self.dat, self.mod)

    def scan(self, code, name=None, *, mod=None):
        pack = core.msgpack.packb
        entries = pack([dict(name=name or self.name, hash=code*26, category='All', key=ord(code))])
        other = pack([])
        toc = pack({'asset':[0,len(entries)], 'raw_asset':[len(entries), len(other)]})
        path = self.dat/code
        path.write_bytes(toc+entries+other)
        with patch.object(core,'find_manifest',return_value=path):
            return core.Catalog.scan(self.dat, self.logs.append, mod=self.mod if mod is None else mod)

    def bundles(self, cat, internal=None):
        (self.mod/('A'*26)).write_bytes(b'UnityFS\0example')
        names = {(internal or self.name)+'.a':object()}
        textures = {'portrait':NS(m_Width=512,m_Height=512)}
        with patch.object(core,'HOME',self.home), patch.object(core,'load_bundle'), \
                patch.object(core,'objects',side_effect=[names,textures]), \
                patch.object(core.legacy_bundle,'recover',side_effect=AssertionError('unexpected')):
            result = core.scan_mods(cat,self.mod,b'test',self.logs.append)
        self.assertEqual(len(result),1)
        return result[0]

    def test_two_archives_atomic_dedup_and_no_mod(self):
        for root in self.folders:
            p = root/(self.current.signature+'.manifest')
            stamp = p.stat().st_mtime_ns
            self.scan('B')
            self.assertEqual(stamp,p.stat().st_mtime_ns)
            self.assertEqual(len(list(root.iterdir())),2)
            self.assertEqual(p.read_bytes(),self.current.manifest.read_bytes())
        self.scan('C',mod='')
        self.assertEqual(len(list(self.folders[0].iterdir())),3)
        self.assertFalse((self.dat/'.wb-swap').exists())

    def test_history_survives_bad_first_copy_and_resolves_current_only(self):
        (self.folders[0]/(self.old.signature+'.manifest')).write_bytes(b'bad')
        item = self.bundles(self.current)
        self.assertTrue(item['from_history'])
        self.assertEqual(item['target_hash'],'B'*26)
        self.assertEqual(item['stable_name'],self.name)
        self.assertTrue(any('불일치' in l for l in self.logs))

    def test_current_wins(self):
        with patch.object(history,'previous_bundles',side_effect=AssertionError):
            item = self.bundles(self.old)
        self.assertEqual(item['target_hash'],'A'*26)
        self.assertNotIn('from_history',item)

    def test_removed_wrong_name_and_conflict(self):
        removed = self.scan('C','other')
        self.assertIn('유일하게',self.bundles(removed)['error'])
        self.assertIn('내부',self.bundles(self.current,'different')['error'])
        self.scan('A','different')
        self.assertIn('서로 다른',self.bundles(self.current)['error'])

    def test_read_only_location(self):
        blocked = self.home/'new'
        blocked.mkdir()
        (blocked/'.wb-swap').write_bytes(b'blocked')
        cat=self.scan('C',mod=blocked)
        self.assertTrue((self.folders[0]/(cat.signature+'.manifest')).exists())
        self.assertTrue(any('백업 실패' in s for s in self.logs))

    def test_card_dds_fallback_current_override_and_ambiguity(self):
        sk=self.home/'textures'
        sk.mkdir()
        old=sk/'ABCD0001.dds'
        old.touch()
        slot=NS(entry={'name':card_mode.PREFIX+'123456780'},filename=old.name)
        lib=card_mode.Library.__new__(card_mode.Library)
        lib.cat=self.old
        lib.custom=self.home/'custom'
        lib.slots={'123456780':slot}
        lib.sources(self.mod,sk)
        lib.cat=self.current
        slot.filename='BCD00002.dds'
        lib.sources(self.mod,sk)
        self.assertEqual(slot.skin,old)
        self.assertEqual(lib.history_matches,{'123456780'})
        direct=sk/slot.filename
        direct.touch()
        lib.sources(self.mod,sk)
        self.assertEqual(slot.skin,direct)
        self.assertFalse(lib.history_matches)
        slot.filename='00000003.dds'
        lib.sources(self.mod,sk)
        self.assertIsNone(slot.skin)
        lib.custom.mkdir()
        custom=lib.custom/'123456780.dds'
        custom.touch()
        lib.sources(self.mod,sk)
        self.assertEqual(slot.skin,custom)

    def test_card_hash_ambiguity_and_evolution(self):
        a=NS(entry={'name':'front'}, filename='00000001.dds')
        b=NS(entry={'name':'back'}, filename='00000001.dds')
        history.card_sources(self.old,self.mod,{'a':a,'b':b},{},self.logs.append)
        a.filename='00000002.dds'
        files={'00000001.dds':self.home/'skin.dds'}
        self.assertFalse(history.card_sources(self.current,self.mod,{'a':a},files,self.logs.append))
