import json,tempfile,unittest,os,shutil
from pathlib import Path
from unittest.mock import patch,Mock
from types import SimpleNamespace
from PIL import Image
import core,wb_workflow as wf,specialk_mods as sk,card_dds,card_mode,portable_import,thumb_cache

class BatchTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=r=Path(tmp.name).resolve()
        for p in [patch.object(core,'HOME',r/'data'),patch.object(core,'guard_game_closed'),patch.object(core,'prepare',self.prepare)]:
            p.start();self.addCleanup(p.stop)
        self.back=r/'backup';self.sk=r/'Special K';self.sk.mkdir()
        m=r/'manifest';m.write_bytes(b'manifest')
        rows=[dict(name='u_'+lid,hash=c*26) for c,lid in zip('AB',['1221','1224'])]
        self.cat=core.Catalog(r/'dat',m,rows,{'1221':'A','1224':'B'})
        self.items=[];self.targets=[]
        for row in rows:
            target=self.cat.path(row);target.parent.mkdir(parents=True);target.write_bytes(b'original')
            self.targets.append(target)
            self.items.append(dict(status='분류 완료',leader_id=row['name'][2:],source=str(r/'mods/aa'/row['hash']),stable_name=row['name'],source_sha='version1'))
    def prepare(self,cat,item,base,stage):
        e=cat.resolve(item['stable_name']);target=cat.path(e)
        path=stage/e['hash'];path.write_bytes(item['source_sha'].encode())
        return dict(target=str(target),stable_name=e['name'],before_sha=core.digest(target.read_bytes()),after_sha=core.digest(path.read_bytes()),staged=str(path),status='적용 준비 완료')
    def apply(self,off=(),**kwargs):
        return wf.apply_enabled(self.cat,None,self.items,off,{},{},self.back,dds_root=self.sk,**kwargs)
    def test_cancel(self):
        confirm=Mock(return_value=False)
        self.assertTrue(self.apply(confirm=confirm)['cancelled'])
        self.assertEqual(confirm.call_args.args[0]['replace'],2)
        self.assertFalse(self.back.exists())
    def test_second_replace_fails(self):
        replace=os.replace
        def fail(src,dst):
            if Path(dst)==self.targets[1]:raise OSError('second failed')
            return replace(src,dst)
        with patch.object(os,'replace',fail),self.assertRaisesRegex(RuntimeError,'되돌렸습니다'):self.apply()
        self.assertEqual([p.read_bytes() for p in self.targets],[b'original']*2)
        self.assertEqual(portable_import.read(next(self.back.rglob('session.json')))['state'],'rolled_back')
    def test_disabled_after_two_versions(self):
        sessions=self.apply()['sessions']
        for i in self.items:i['source_sha']='version2'
        result=self.apply(sessions=sessions)
        out=self.apply(['1221','1224'],sessions={'1221':result['sessions']['1221']})
        self.assertEqual(out['restored'],['1221'])
        self.assertEqual(out['skipped'],['1224'])
        self.assertEqual([p.read_bytes() for p in self.targets],[b'original',b'version2'])
    def test_mismatched_session_preflight(self):
        s=self.apply()['sessions']
        with patch.object(core,'apply_plan') as execute,self.assertRaises(ValueError):
            self.apply(['1224'],sessions={'1224':s['1221']})
        execute.assert_not_called()
    def test_dds_failure_restores_game_and_ledger(self):
        session=self.apply()['sessions']['1221']
        self.items[1]['source_sha']='version2'
        source=self.root/'ABCDEF12.dds';source.write_bytes(b'dds')
        self.items.append(dict(kind='dds',leader_id='1503',status='분류 완료',source=str(source),stable_name='dds',source_sha=core.digest(b'dds')))
        core.write_json(sk.ledger_path(),{'old':{}})
        dest=self.sk/source.name;dest.write_bytes(b'prev')
        base=self.root/'mods';src=base/card_dds.FOLDER/'A1B2C3D4.dds';src.parent.mkdir(parents=True);src.write_bytes(b'card')
        generic=self.sk/src.name
        real=card_dds.apply
        def fail(*args):
            real(*args)
            self.assertEqual(dest.read_bytes(),b'dds')
            self.assertTrue(generic.exists())
            self.assertEqual(self.targets[0].read_bytes(),b'original')
            raise OSError('generic failed')
        with patch.object(card_dds,'apply',fail),self.assertRaisesRegex(RuntimeError,'generic failed'):
            self.apply(['1221'],sessions={'1221':session},card_base=base)
        self.assertEqual(dest.read_bytes(),b'prev')
        self.assertFalse(generic.exists())
        self.assertEqual(sk.ledger(),{'old':{}})
        self.assertEqual(portable_import.read(Path(session))['state'],'applied')
        self.assertEqual([p.read_bytes() for p in self.targets],[b'version1']*2)
    def test_delete_recovery(self):
        src=self.root/'1234ABCD.dds';src.write_bytes(b'x')
        dest=self.sk/src.name;shutil.copy2(src,dest)
        self.items.append(dict(kind='dds',leader_id='1007',status='분류 완료',source=str(src),stable_name='dds',source_sha=core.digest(b'x')))
        with patch.object(card_dds,'apply',side_effect=OSError('failed')),self.assertRaises(RuntimeError):self.apply(['1007'])
        self.assertEqual(dest.read_bytes(),b'x')
        self.assertFalse((sk.disabled_archive('1007')/src.name).exists())
        self.assertFalse(sk.ledger_path().exists())
    def test_migrate_sessions(self):
        old=self.root/'old';new=self.root/'new';new.mkdir()
        self.back=old/'data/backups'
        sessions=self.apply()['sessions']
        core.write_json(old/portable_import.PREF,dict(sessions=sessions,mod_bundle_directory='mods',backup_directory=str(self.back)))
        core.write_json(old/'data/cards/disabled.json',['a'])
        core.write_json(new/portable_import.PREF,dict(test=1))
        files=portable_import.inventory(old,new)
        archive=portable_import.copy_portable(old,new,files)
        self.assertTrue((archive/portable_import.PREF).exists())
        self.assertEqual(portable_import.read(new/'data/cards/disabled.json'),['a'])
        old.rename(self.root/'moved')
        core.restore(self.cat,portable_import.read(new/portable_import.PREF)['sessions']['1221'])
        self.assertEqual(self.targets[0].read_bytes(),b'original')
    def test_invalid_backup_does_not_overwrite(self):
        old=self.root/'old';new=self.root/'new';new.mkdir()
        core.write_json(old/portable_import.PREF,dict(sessions={'1224':str(old/'missing')},mod_bundle_directory='mods'))
        core.write_json(new/portable_import.PREF,dict(test=1))
        with self.assertRaises(ValueError):portable_import.copy_portable(old,new,portable_import.inventory(old,new))
        self.assertEqual(portable_import.read(new/portable_import.PREF),dict(test=1))
    def test_thumb_cache(self):
        cache=thumb_cache.Thumbs(self.root/'thumbs')
        decode=Mock(side_effect=lambda:Image.new('RGB',(90,180),'red'))
        for key in ['a','a','b']:self.assertEqual(cache.get(key,40,decode).size,(20,40))
        self.assertEqual(decode.call_count,2)
        for p in cache.folder.glob('*.png'):p.write_bytes(b'broken')
        cache.get('a',40,decode);self.assertEqual(decode.call_count,3)
    def test_index_only_changes(self):
        lib=card_mode.Library.__new__(card_mode.Library)
        lib.home=self.root;lib.roots=set();lib.groups=[('card','pack',['a','b'])];lib.slots={};lib.errors={};lib.index=SimpleNamespace(records={})
        for e,k in zip(self.cat.entries,'ab'):
            e['size']=8;self.cat.byname[card_mode.PREFIX+k]=[e]
        with patch.object(card_mode,'unpack',return_value=(None,None)),patch.object(card_mode,'dds_key',return_value='00000000.dds'):
            lib.scan(self.cat,lambda _:None)
            with patch.object(core,'write_json',wraps=core.write_json) as write:
                lib.scan(self.cat,lambda _:None);write.assert_not_called()
                self.targets[1].write_bytes(b'modified')
                os.utime(self.targets[1],(20000,20000))
                lib.scan(self.cat,lambda _:None)
                write.assert_called_once()
                self.assertEqual(write.call_args.args[0].name,'index-changes.json')
                self.assertEqual(list(write.call_args.args[1]),['B'*26])

