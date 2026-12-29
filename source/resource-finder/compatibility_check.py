"""Isolated release check: modify and restore copied targets, never the game."""
from pathlib import Path
import tempfile,shutil
from unittest.mock import patch
import core

def verify(data,report_path):
    items=data['items'];game=core.Catalog.scan(data['dat'],manifest=data['manifest'])
    originals={str(game.path(game.resolve(i['stable_name']))):core.digest(game.path(game.resolve(i['stable_name'])).read_bytes()) for i in items}
    sources={i['source']:core.digest(Path(i['source']).read_bytes()) for i in items}
    (core.HOME/'tmp').mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=core.HOME/'tmp',prefix='compat-check-') as temp:
        temp=Path(temp);manifest=temp/'manifest';manifest.write_bytes(game.manifest.read_bytes())
        entries=[game.resolve(i['stable_name']) for i in items]
        fixture=core.Catalog(temp/'dat',manifest,entries,game.labels)
        for e in entries:
            target=fixture.path(e);target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(game.path(e),target)
        plans=[core.prepare(fixture,i,core.KNOWN_BASE,temp/'stage') for i in items]
        assert all(p['status']=='적용 준비 완료' for p in plans)
        assert sum(p['missing_count'] for p in plans)==data['expected_missing']
        for i,p in zip(items,plans):
            e=fixture.resolve(i['stable_name'])
            staged=core.bundle.decrypt_bytes(Path(p['staged']).read_bytes(),core.KNOWN_BASE,e['key'])
            authored=core.bundle.decrypt_bytes(Path(i['source']).read_bytes(),bytes.fromhex(i['base']),i['key'])
            assert staged==authored
        with patch.object(core,'guard_game_closed'):
            session=core.apply_plan(fixture,plans,temp/'backups')
            again=[core.prepare(fixture,i,core.KNOWN_BASE,temp/'second') for i in items]
            assert all(p['status']=='이미 적용됨' for p in again)
            assert sum(p['missing_count'] for p in again)==data['expected_missing']
            core.restore(fixture,session)
        for e in entries:assert core.digest(fixture.path(e).read_bytes())==originals[str(game.path(e))]
    assert all(core.digest(Path(p).read_bytes())==sha for p,sha in originals.items())
    assert all(core.digest(Path(p).read_bytes())==sha for p,sha in sources.items())
    core.write_json(report_path,dict(status='passed',bundles=len(items),missing_count=data['expected_missing'],authored_bytes_preserved=True,copied_targets_apply_and_restore=True,warning_retained_after_apply=True,real_game_files_modified=False,source_mods_modified=False))

def verify_cards(game):
    """Offline single-card roundtrip in a throwaway installation without Special K."""
    from PIL import Image
    import card_mode as cm
    key='101141100'
    entry=game.resolve(cm.PREFIX+key)
    master=game.resolve('Master/mastermemory.bytes')
    with tempfile.TemporaryDirectory() as td:
        root=Path(td).resolve()
        manifest=root/'manifest';manifest.write_bytes(game.manifest.read_bytes())
        cat=core.Catalog(root/'dat',manifest,[entry,master])
        for e in cat.entries:
            target=cat.path(e)
            assert target.resolve().is_relative_to(root)
            target.parent.mkdir(exist_ok=True,parents=True)
            source=game.path(e)
            if e==entry:
                # The installed test card can already be modded. Only use a verified
                # original backup for the isolated fixture, never restore the live game.
                index=cm.PatchIndex(game,root/'state','')
                refs=cm.history(game,index.roots)
                sha=core.digest(source.read_bytes())
                seen=set()
                while (ref:=refs.get((e['name'],e['hash'],sha))):
                    assert sha not in seen
                    seen.add(sha)
                    sha,source=ref
                    assert core.digest(source.read_bytes())==sha
                pristine=source
            shutil.copyfile(source,target)
        def load():return cm.Library(cat,root/'state',root/'backup',root/'mods')
        lib=load()
        slot=lib.slots[key]
        src=root/'mods'/'dds_for_specialK'/slot.filename
        src.parent.mkdir(parents=True)
        sample=root/'커스텀.png'
        Image.new('RGB',(60,40),'blue').save(sample)
        _,tex=cm.unpack(slot.original,entry)
        src.write_bytes(cm.dds(tex,cm.encode(sample,tex)))
        lib=load();slot=lib.slots[key]
        assert slot.skin==src
        from PIL import Image as PngImage
        assert cm.export(root/'png',[('card',slot,True),('card',slot,False)])==(2,0)
        outputs=list((root/'png').glob('*.png'))
        assert len(outputs)==2
        for output in outputs:
            with PngImage.open(output) as result:
                assert result.format=='PNG' and result.size==tex.image.size and result.mode=='RGBA'
        with patch.object(core,'guard_game_closed'):
            assert lib.apply([slot])==(1,0)
            lib=load();slot=lib.slots[key]
            assert slot.applied and cm.unpack(slot.target,entry)[1].get_image_data()==src.read_bytes()[148:]
            with patch.object(cm,'encode',side_effect=AssertionError('unchanged file decoded')):
                assert lib.apply([slot])==(0,0) and lib.skipped==1
            assert all(p.is_file() for p in lib.index.paths)
            migrated=cm.Library(cat,root/'new-state',root/'new-backup',root/'mods')
            assert migrated.slots[key].applied
            assert migrated.apply([migrated.slots[key]])==(0,0) and migrated.skipped==1
            Image.new('RGB',(50,50),'red').save(sample)
            lib.drop(key,sample)
            assert lib.apply([slot])==(1,0)
            lib=load();slot=lib.slots[key]
            assert cm.unpack(slot.target,entry)[1].image.getpixel((50,50))[0]>235
            lib.toggle(key)
            assert lib.apply(lib.targets(None))==(1,1)
            assert cat.path(entry).read_bytes()==pristine.read_bytes()
    return True
