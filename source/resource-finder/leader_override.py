"""Local, per-source texture replacements. Only the usual Apply writes game files."""
from pathlib import Path
import os, uuid
import core

def location(item):
    source=Path(item.get('source',''))
    tag=[os.path.normcase(str(source.absolute())),item.get('source_sha',''),item.get('stable_name','')]
    if item.get('kind')=='dds' and str(item.get('package','')).startswith('Special K connected/'):
        tag[0]=item['package']
    key=core.digest(repr(tag).encode())
    return core.HOME/'leader-custom'/key/(source.name if item.get('kind')=='dds' else 'texture.bundle')

def revision(item):
    if not item.get('source'):return None
    try:s=location(item).stat()
    except FileNotFoundError:return None
    return (str(location(item)),s.st_mtime_ns,s.st_size)

def effective(item):
    if not revision(item):return item
    path=location(item)
    if core.digest(Path(item['source']).read_bytes())!=item['source_sha']:
        raise ValueError('MOD 원본이 변경되었습니다. 다시 검색하세요.')
    return dict(item,source=str(path),source_sha=core.digest(path.read_bytes()))

def replace(item,path):
    import card_mode as cm
    from PIL import Image
    path=Path(path)
    src=Path(item['source'])
    original=src.read_bytes()
    if core.digest(original)!=item['source_sha']:raise ValueError('MOD 원본이 변경되었습니다. 다시 검색하세요.')
    pic=cm.upright(path)
    dest=location(item)
    dest.parent.mkdir(parents=True,exist_ok=True)
    tmp=dest.with_name(uuid.uuid4().hex+'.tmp')
    try:
        if item.get('kind')=='dds':
            with Image.open(src) as old:size=old.size
            if path.suffix.lower()=='.dds' and pic.size==size:
                tmp.write_bytes(path.read_bytes())
            else:
                pic.resize(size,Image.Resampling.LANCZOS).transpose(cm.FLIP).save(tmp,'DDS')
            if cm.upright(tmp).size!=size:raise ValueError('DDS 크기 확인 실패')
        else:
            base=bytes.fromhex(item['base'])
            env=core.load_bundle(original,base,item['key'])
            textures=core.objects(env,'Texture2D')
            if len(textures)!=1:raise ValueError('텍스처가 한 장인 리소스만 교체할 수 있습니다.')
            name,tex=next(iter(textures.items()))
            size=(tex.m_Width,tex.m_Height)
            if item['stable_name'].startswith('Prefabs/') and pic.size!=size:
                raise ValueError(f'모션용 이미지는 원본과 같은 {size[0]}×{size[1]} 크기로 지정하세요.')
            if tex.m_TextureFormat not in cm.FORMATS:raise ValueError('지원하지 않는 텍스처 형식입니다.')
            raw=cm.encode(path,tex)
            if tex.m_StreamData.size:cm.replace_stream(env,tex,raw)
            else:
                tex.image_data=raw
                tex.save()
            encoded=core.bundle.decrypt_bytes(env.file.save(packer='original'),base,item['key'])
            check=core.load_bundle(encoded,base,item['key'])
            if core.objects(check,'Texture2D')[name].get_image_data()!=raw:raise ValueError('교체 이미지 확인 실패')
            tmp.write_bytes(encoded)
        if item.get('kind')=='dds' and str(item.get('package','')).startswith('Special K connected/'):
            # A connected DDS may itself be the target. Keep its verified original.
            saved=dest.parent/'original'/dest.name
            saved.parent.mkdir(exist_ok=True)
            if not saved.exists():
                with saved.open('xb') as fp:fp.write(original)
            if core.digest(saved.read_bytes())!=item['source_sha']:raise ValueError('DDS 보존본 확인 실패')
        os.replace(tmp,dest)
    finally:tmp.unlink(missing_ok=True)
    return size
