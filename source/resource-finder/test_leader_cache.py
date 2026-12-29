from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

import core
import leader_cache as cache


class LeaderCacheTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.mod=self.root/'mod'
        self.mod.mkdir()
        manifest=self.root/'manifest'
        manifest.write_bytes(b'patch1')
        entries=[dict(name=ch,hash=ch*26,category='All') for ch in 'AB']
        self.cat=core.Catalog(self.root/'Persistent/dat',manifest,entries)
        self.items=[]
        for e in entries:
            dest=self.cat.path(e)
            dest.parent.mkdir(parents=True)
            dest.write_bytes(b'original')
            self.items.append(dict(source_sha='sha_'+e['name'],leader_id='1007',
                stable_name=e['name'],old_hash=e['hash'],status='분류 완료'))
        def check(cat,item,base,stage):
            self.assertIsNone(stage)
            target=cat.path(cat.resolve(item['stable_name']))
            return dict(status='적용 준비 완료',missing_count=1,cleanup=False,
                        before_sha=core.digest(target.read_bytes()))
        mock=patch.object(core,'prepare',side_effect=check)
        self.prepare=mock.start()
        self.addCleanup(mock.stop)

    def inspect(self):
        return cache.inspect_all(self.cat,None,self.items,self.mod)

    def test_change_one_and_reuse_across_app_and_unrelated_patch(self):
        results,stats=self.inspect()
        self.assertEqual(stats['checked'],2)
        files=cache.paths(self.cat,self.mod)
        self.assertEqual(files[0].read_bytes(),files[1].read_bytes())
        self.assertNotIn(str(self.root),files[0].read_text(encoding='utf8'))
        files[0].unlink()
        self.cat.manifest.write_bytes(b'patch2')
        self.cat.signature=core.digest(b'patch2')
        self.assertEqual(self.inspect()[1]['reused'],2)
        self.assertEqual(self.prepare.call_count,2)
        self.assertTrue(files[0].exists())
        self.cat.path(self.cat.entries[0]).write_bytes(b'changed!')
        self.assertEqual(self.inspect()[1]['checked'],1)
        self.assertEqual(self.prepare.call_args.args[1]['stable_name'],'A')
        self.items[1]['source_sha']='changed_mod'
        self.assertEqual(self.inspect()[1]['checked'],1)
        self.assertEqual(self.prepare.call_args.args[1]['stable_name'],'B')
        self.assertEqual(list(self.inspect()[0].values()),list(results.values()))

    def test_corruption_or_invalid_schema_is_a_miss(self):
        self.inspect()
        a,b=cache.paths(self.cat,self.mod)
        a.write_text('not json')
        b.write_text('{"schema":0,"checks":{}}')
        self.assertEqual(self.inspect()[1]['checked'],2)

    def test_never_trust_file_operations_from_disk(self):
        self.inspect()
        for f in cache.paths(self.cat,self.mod):
            data=json.loads(f.read_text(encoding='utf8'))
            for value in data['checks'].values():value.update(staged='wrong',target='wrong')
            f.write_text(json.dumps(data))
        for value in self.inspect()[0].values():
            self.assertEqual(set(value),{'status','cleanup','missing_count'})

    def test_broken_item_only_retried(self):
        target=self.cat.path(self.cat.entries[0])
        target.unlink()
        self.assertEqual(self.inspect()[1]['failed'],1)
        target.write_bytes(b'back')
        stats=self.inspect()[1]
        self.assertEqual((stats['checked'],stats['reused']),(1,1))

    def test_disabled_storage_and_duplicate_sources(self):
        self.items.append(dict(self.items[0]))
        with patch.object(cache,'save',side_effect=PermissionError('readonly')):
            results,stats=self.inspect()
        self.assertEqual((len(results),len(stats['warnings'])),(2,2))
        self.assertEqual(self.prepare.call_count,2)

    def test_ignore_dds_and_unclassified(self):
        self.items[0]['kind']='dds'
        self.items[1]['status']='확인 필요'
        self.assertEqual(self.inspect()[0],{})
        self.prepare.assert_not_called()



