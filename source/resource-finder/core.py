from __future__ import annotations
import card_dds
import os,sys,json,hashlib,uuid,re,shutil,threading,collections,copy,time,subprocess,warnings
warnings.filterwarnings("ignore",message="No valid Unity version found.*")
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
ROOT=Path(__file__).resolve().parent
if (ROOT/'deps').exists():sys.path.insert(0,str(ROOT/'deps'))
import msgpack,lz4.block,UnityPy
import bundle_support as bundle
import base_solver,legacy_bundle
UnityPy.config.FALLBACK_UNITY_VERSION='2022.3.21f1'
DEFAULT_DAT=''
DEFAULT_MOD=''
APP_DIR=Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) else ROOT.parent/'app'
HOME=APP_DIR/'data' if getattr(sys,'frozen',False) else ROOT.parent
KNOWN_BASE=bytes.fromhex('532b4631e4a7b9473e7cfb')

def digest(data):return hashlib.sha256(data).hexdigest()
def write_json(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.tmp');temp.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8');os.replace(temp,path)
def read_value(raw):
    u=msgpack.Unpacker(raw=False,strict_map_key=False,max_buffer_size=256*1024*1024);u.feed(raw);value=next(u);return value,u.tell()
def table(raw,end,pair):
    v,_=read_value(raw[end+pair[0]:end+pair[0]+pair[1]])
    if isinstance(v,msgpack.ExtType) and v.code==99:
        size,skip=read_value(v.data);v,_=read_value(lz4.block.decompress(v.data[skip:],uncompressed_size=size))
    if not isinstance(v,list):raise ValueError('지원하지 않는 목록 형식')
    return v

def find_manifest(dat,log=lambda s:None):
    candidates=[]
    for bucket in os.scandir(dat):
        if bucket.is_dir():
            for f in os.scandir(bucket.path):
                if f.is_file() and 512*1024<=f.stat().st_size<=16*1024*1024:candidates.append(f.path)
    log(f'패치 파일 목록 찾는 중 · 후보 {len(candidates):,}개')
    def probe(p):
        try:
            with open(p,'rb') as f:head=f.read(64)
            if 0x82<=head[0]<=0x88 and b'asset' in head:
                raw=Path(p).read_bytes();toc,end=read_value(raw)
                if isinstance(toc,dict) and 'asset' in toc and 'raw_asset' in toc:return p
        except (OSError,ValueError,StopIteration):pass
    with ThreadPoolExecutor(max_workers=8) as pool:found=[p for p in pool.map(probe,candidates) if p]
    if not found:raise ValueError('이 dat 폴더에서 게임 파일 목록을 찾지 못했습니다.')
    return Path(max(found,key=lambda p:Path(p).stat().st_mtime_ns))

class Catalog:
    def __init__(self,dat,manifest,entries,labels=None):
        self.dat=Path(dat).resolve();self.manifest=Path(manifest);self.entries=entries
        self.signature=digest(self.manifest.read_bytes());self.labels=labels or {}
        self.byname=collections.defaultdict(list);self.byhash={}
        for e in entries:self.byname[e['name']].append(e);self.byhash[e['hash']]=e
    @classmethod
    def scan(cls,dat,log=lambda s:None,manifest=None):
        path=Path(manifest) if manifest else find_manifest(dat,log)
        raw=path.read_bytes();toc,end=read_value(raw);entries=[]
        for name,fields in [('asset',['name','hash','asset_id','all_deps','key','size','category','group','checksum']),('raw_asset',['name','hash','size','category','flag','key'])]:
            for row in table(raw,end,toc[name]):
                e=dict(zip(fields,row)) if isinstance(row,list) else dict(row);e['raw']=name=='raw_asset';entries.append(e)
        obj=cls(dat,path,entries)
        try:
            master=obj.resolve('Master/mastermemory.bytes');data=obj.path(master).read_bytes();mt,me=read_value(data)
            translations=dict(table(data,me,mt['MasterTextLabel']))
            for row in table(data,me,mt['LeaderSkinMaster']):obj.labels[str(row[0])]=translations.get(f'LSPT_N{row[0]}',row[1])
        except Exception:obj.labels={'1224':'루미오르'}
        log(f'현재 패치 목록 {len(entries):,}개 · 리더 {len(obj.labels)}명')
        return obj
    def path(self,e):
        if not re.fullmatch(r'[A-Z2-7]{20,40}',e['hash']):raise ValueError('올바르지 않은 리소스 해시')
        return self.dat/e['hash'][:2]/e['hash']
    def resolve(self,name):
        rows=[e for e in self.byname.get(name,[]) if e.get('category')=='All'] or self.byname.get(name,[])
        if len(rows)!=1:raise ValueError('현재 패치에서 대상을 유일하게 찾지 못했습니다: '+name)
        return rows[0]
    def leader(self,name):
        for token in re.findall(r'(?<!\d)(1\d{3})(?!\d)',name):
            if token in self.labels:return token,self.labels[token]
        return '', '기타'
    def ensure_current(self):
        if digest(self.manifest.read_bytes())!=self.signature:raise ValueError('검사 중 패치 목록이 변경되었습니다. 패치 재검색부터 실행하세요.')

def verify_base(catalog,base):
    tested=0
    for e in catalog.entries:
        if e.get('category')!='All' or not 2000<e.get('size',0)<100000:continue
        p=catalog.path(e)
        if not p.exists():continue
        try:
            if not bundle.verify_bundle(str(p),base,e['key'])['ok']:return False
            tested+=1
            if tested>=2:return True
        except Exception:continue
    return False

def get_base(catalog,log=lambda s:None):
    cache=HOME/'state'/'base-key.json'
    if cache.exists():
        saved=json.loads(cache.read_text(encoding='utf-8'))
        candidate=bytes.fromhex(saved['base'])
        if saved.get('signature')==catalog.signature and verify_base(catalog,candidate):return candidate
    if verify_base(catalog,KNOWN_BASE):base=KNOWN_BASE
    else:
        log('이번 패치의 암호화 키 계산 중 · 게임 파일은 읽기만 합니다')
        rows=[]
        def probe(e):
            try:
                p=catalog.path(e);info=bundle.parse_bundle(str(p));nodes=info['nodes']
                return dict(p=str(p),n=e['name'],k=e['key'],ds=info['data_start'],n0=nodes[0],pre=repr([(n[0],n[1]) for n in nodes]))
            except Exception:return None
        with ThreadPoolExecutor(max_workers=8) as pool:
            for row in pool.map(probe,[e for e in catalog.entries if e.get('category')=='All']):
                if row:rows.append(row)
        pairs=base_solver.pick_pairs(rows,80);base=None
        for length in range(2,65):
            eqs,used=base_solver.build_rows(pairs,length*8)
            if len(eqs)<64:continue
            piv,solution,null,ok=base_solver.gauss(eqs,length*8)
            if not ok or len(null)>12:continue
            for combo in range(1<<len(null)):
                v=solution
                for i,free in enumerate(null):
                    if combo>>i&1:v^=free
                candidate=v.to_bytes(length,'little')
                if base_solver.verify(candidate,rows):base=candidate;break
            if base:break
        if not base:raise ValueError('이번 패치의 키를 검증하지 못해 교체를 중단했습니다.')
    write_json(cache,dict(signature=catalog.signature,base=base.hex()));return base

def load_bundle(data,base,key):return UnityPy.load(bundle.decrypt_bytes(data,base,key))

def preview_textures(item):
    from PIL import Image
    raw=Path(item['source']).read_bytes()
    if digest(raw)!=item['source_sha']:raise ValueError('MOD 원본이 변경되었습니다. 다시 검색해주세요.')
    env=load_bundle(raw,bytes.fromhex(item['base']),item['key']);images=[]
    for name,texture in objects(env,'Texture2D').items():
        image=texture.image.convert('RGBA');size=image.size
        image.thumbnail((950,650),Image.Resampling.LANCZOS);images.append((name,size,image))
    return images
def objects(env,kind):
    result={}
    for o in env.objects:
        if o.type.name==kind:
            value=o.read()
            if value.m_Name in result:raise ValueError('중복된 내부 리소스 이름: '+value.m_Name)
            result[value.m_Name]=value
    return result

def atlas_layout(env):
    out={}
    for name,ob in objects(env,'TextAsset').items():
        if name.endswith('.atlas'):
            data=ob.m_Script;out[name]=digest(data.encode('utf-8','surrogateescape') if isinstance(data,str) else bytes(data))
    return out

def scan_mods(catalog,modroot,base,log=lambda s:None):
    files=[p for p in Path(modroot).rglob('*') if not card_dds.reserved(p,modroot) and '.wb-swap' not in p.parts and p.is_file() and p.suffix.lower() not in ('.zip','.dds')]
    legacy_bundle.BASE=base;templates=collections.defaultdict(set);results=[]
    saved_path=HOME/'state'/'mod-library.json'
    saved=json.loads(saved_path.read_text(encoding='utf-8')) if saved_path.exists() else []
    known={item.get('source_sha'):item for item in saved if item.get('stable_name') and item.get('key') is not None}
    # Collect known compression prefixes from this MOD set, without rendering images.
    for p in files:
        e=catalog.byhash.get(p.name)
        if not e:continue
        try:
            data=p.read_bytes();off,ci,ui,ct=legacy_bundle.header(data);plain=bundle.decrypt_bytes(data,base,e['key']);comp=plain[off:off+ci]
            if legacy_bundle.valid_info(legacy_bundle.decomp(comp,ui,ct),ui):templates[ct].add(comp[:8])
        except Exception:pass
    for index,p in enumerate(files):
        log(f'MOD 내부 이름 확인 · {index+1}/{len(files)} · {p.name}')
        item=dict(source=str(p),source_sha=digest(p.read_bytes()),old_hash=p.name,status='확인 필요',stable_name='',error='')
        try:
            data=p.read_bytes()
            if not data.startswith(b'UnityFS\0'):continue
            previous=known.get(item['source_sha'])
            if previous:
                item.update({k:previous[k] for k in ('stable_name','key','base','textures','leader','leader_id')})
                if previous.get('resource_warning'):item['resource_warning']=previous['resource_warning']
                entry=catalog.resolve(item['stable_name']);item['target_hash']=entry['hash'];item['status']='분류 완료'
                current=catalog.path(entry);item['installed_same_file']=current.exists() and digest(current.read_bytes())==item['source_sha']
                results.append(item);continue
            e=catalog.byhash.get(p.name);key=e['key'] if e else legacy_bundle.recover(data,templates)
            if key is None:raise ValueError('옛 번들의 키를 확인하지 못했습니다. 이전 패치 목록이 필요할 수 있습니다.')
            env=load_bundle(data,base,key);names=objects(env,'AssetBundle')
            if len(names)!=1:raise ValueError('내부 번들 이름이 유일하지 않습니다.')
            stable=next(iter(names)).removesuffix('.a')
            entry=catalog.resolve(stable)
            item.update(stable_name=stable,key=key,base=base.hex(),target_hash=entry['hash'],leader=catalog.leader(stable)[1],leader_id=catalog.leader(stable)[0],status='분류 완료')
            item['textures']=[dict(name=n,width=o.m_Width,height=o.m_Height) for n,o in objects(env,'Texture2D').items()]
            if not item['textures']:raise ValueError('이미지 텍스처가 없는 번들입니다.')
            current=catalog.path(entry)
            item['installed_same_file']=current.exists() and digest(current.read_bytes())==item['source_sha']
        except Exception as exc:item['error']=str(exc)
        results.append(item)
    return results

def script_bytes(ob):
    data=ob.m_Script
    return data.encode('utf-8','surrogateescape') if isinstance(data,str) else bytes(data)

def prepare(catalog,item,base,stage):
    catalog.ensure_current();entry=catalog.resolve(item['stable_name']);source=Path(item['source']);target=catalog.path(entry)
    raw=source.read_bytes()
    if digest(raw)!=item['source_sha']:raise ValueError('MOD 원본이 분류 이후 변경되었습니다. MOD를 다시 분류하세요.')
    before=target.read_bytes();oldbase=bytes.fromhex(item['base'])
    decoded=bundle.decrypt_bytes(raw,oldbase,item['key'])
    mod=UnityPy.load(decoded);current=load_bundle(before,base,entry['key'])
    bundle_names=list(objects(mod,'AssetBundle'))
    if bundle_names!=[entry['name']+'.a']:raise ValueError('MOD 내부 이름과 현재 패치의 대상 이름이 다릅니다.')
    old=objects(mod,'Texture2D');new=objects(current,'Texture2D')
    oldtext=objects(mod,'TextAsset');newtext=objects(current,'TextAsset')
    missing=[dict(type=kind,name=name) for kind,original,replacement in
             [('Texture2D',new,old),('TextAsset',newtext,oldtext)] for name in sorted(set(original)-set(replacement))]
    previous_warning=item.get('resource_warning',{})
    item['resource_warning']=dict(signature=catalog.signature,missing_resources=missing,applicable=False)
    if missing:validate_mod_resources(mod)
    for name in set(newtext)&set(oldtext):
        if name.endswith('.skel'):
            oldversion=re.search(rb'[34]\.[0-9]+\.[0-9]+',script_bytes(oldtext[name])[:50])
            newversion=re.search(rb'[34]\.[0-9]+\.[0-9]+',script_bytes(newtext[name])[:50])
            if oldversion and newversion and oldversion.group().split(b'.')[:2]!=newversion.group().split(b'.')[:2]:
                raise ValueError('Spine 버전이 달라 이 MOD를 그대로 옮길 수 없습니다: '+name)
    # Preserve author-provided skeleton/atlas/texture sets, including custom
    # dimensions. Replacing just a PNG would break these deliberately repacked MODs.
    same=set(old)==set(new) and set(oldtext)==set(newtext)
    for name,src in old.items():
        payload=src.get_image_data()
        if not payload:raise ValueError('MOD 텍스처 데이터가 비어 있습니다: '+name)
        dst=new.get(name)
        if dst is None or (src.m_Width,src.m_Height,src.m_TextureFormat)!=(dst.m_Width,dst.m_Height,dst.m_TextureFormat) or payload!=dst.get_image_data():same=False
    for name,src in oldtext.items():
        if name not in newtext or script_bytes(src)!=script_bytes(newtext[name]):same=False
    cleanup=None
    oldhash=item['old_hash']
    if oldhash not in catalog.byhash:
        oldpath=catalog.path({'hash':oldhash})
        if oldpath.exists() and digest(oldpath.read_bytes())==item['source_sha']:
            cleanup=dict(path=str(oldpath),sha=item['source_sha'],hash=oldhash)
    saved_warning=previous_warning
    if same and saved_warning.get('signature')==catalog.signature:
        missing=saved_warning.get('missing_resources',missing)
    item['resource_warning']=dict(signature=catalog.signature,missing_resources=missing,applicable=True)
    warning=dict(missing_resources=missing,missing_count=len(missing))
    if same:return dict(status='이미 적용됨',stable_name=entry['name'],target=str(target),before_sha=digest(before),cleanup=cleanup,**warning)
    encoded=bundle.decrypt_bytes(decoded,base,entry['key'])
    if bundle.decrypt_bytes(encoded,base,entry['key'])!=decoded:raise ValueError('현재 패치용 번들의 무결성 검증에 실패했습니다.')
    stage=Path(stage);stage.mkdir(parents=True,exist_ok=True);out=stage/(entry['hash']+'.bundle');out.write_bytes(encoded)
    return dict(status='적용 준비 완료',stable_name=entry['name'],target=str(target),before_sha=digest(before),after_sha=digest(encoded),staged=str(out),manifest_signature=catalog.signature,source=str(source),method='스켈레톤·아틀라스·텍스처 세트 이식',cleanup=cleanup,**warning)

def validate_mod_resources(env):
    """A smaller authored bundle is valid when its own references remain intact."""
    for obj in env.objects:
        try:tree=obj.read_typetree()
        except Exception as exc:raise ValueError('MOD 내부 참조를 검증하지 못했습니다: '+obj.type.name) from exc
        def walk(value):
            if isinstance(value,dict):
                if value.get('m_FileID')==0 and value.get('m_PathID') and value['m_PathID'] not in obj.assets_file.objects:
                    raise ValueError('MOD 내부에서 참조하는 구성 파일이 없습니다: '+str(value['m_PathID']))
                for child in value.values():walk(child)
            elif isinstance(value,list):
                for child in value:walk(child)
        walk(tree)
    textures=objects(env,'Texture2D')
    for name,text in objects(env,'TextAsset').items():
        if not name.endswith('.atlas'):continue
        for page in re.findall(rb'(?m)^([^\r\n]+\.(?:png|jpg|jpeg))\r?$',script_bytes(text)):
            texture=Path(page.decode('utf-8').replace('\\','/')).stem
            if texture not in textures:raise ValueError('MOD 아틀라스의 이미지가 없습니다: '+texture)

def guard_game_closed():
    if sys.platform=='win32':
        result=subprocess.run(['tasklist','/FI','IMAGENAME eq ShadowverseWB.exe','/FO','CSV','/NH'],capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW)
        if b'shadowversewb.exe' in result.stdout.lower():raise ValueError('게임을 완전히 종료한 뒤 적용 또는 복원해주세요.')

def apply_plan(catalog,plans,backup_root,*,compact=False):
    guard_game_closed()
    catalog.ensure_current();todo=[p for p in plans if p['status']=='적용 준비 완료']
    cleanups=[copy.deepcopy(p['cleanup']) for p in plans if p.get('cleanup')]
    if not todo and not cleanups:return None
    for item in cleanups:
        if item['hash'] in catalog.byhash or catalog.path({'hash':item['hash']}).resolve()!=Path(item['path']).resolve():raise ValueError('옛 파일이 현재 패치에서 참조되어 정리를 중단했습니다.')
        if digest(Path(item['path']).read_bytes())!=item['sha']:raise ValueError('옛 파일 내용이 달라져 정리를 중단했습니다.')
    # All files are checked before any write. Keep per-file progress for crash recovery.
    for plan in todo:
        entry=catalog.resolve(plan['stable_name'])
        if Path(plan['target']).resolve()!=catalog.path(entry).resolve():raise ValueError('패치 대상 경로가 변경되었습니다.')
        if digest(Path(plan['target']).read_bytes())!=plan['before_sha']:raise ValueError('검사 이후 설치 파일이 변경되었습니다. 다시 검사하세요.')
        if digest(Path(plan['staged']).read_bytes())!=plan['after_sha']:raise ValueError('준비된 MOD 파일의 무결성 검사에 실패했습니다.')
    session=Path(backup_root)/(time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6]);session.mkdir(parents=True)
    record=dict(dat=str(catalog.dat),manifest_signature=catalog.signature,plans=copy.deepcopy(todo),completed=[],cleanups=cleanups,cleanup_completed=[],state='backing_up')
    for i,plan in enumerate(record['plans']):
        backup=session/f'{i:03}.before';shutil.copy2(plan['target'],backup);plan['backup']=str(backup)
        if digest(backup.read_bytes())!=plan['before_sha']:raise ValueError('적용 전 백업 검증 실패')
    for i,item in enumerate(cleanups):
        backup=session/f'{i:03}.orphan';shutil.copy2(item['path'],backup);item['backup']=str(backup)
        if digest(backup.read_bytes())!=item['sha']:raise ValueError('옛 파일 백업 검증 실패')
    record['state']='applying';write_json(session/'session.json',record)
    # Large card batches use the complete, durable plan as the recovery journal.
    # restore() verifies each file against both versions even after process termination.
    try:
        for i,plan in enumerate(record['plans']):
            # Log intent before replacement; recovery verifies the exact resulting digest.
            record['pending']=i
            if not compact:write_json(session/'session.json',record)
            elif digest(Path(plan['target']).read_bytes())!=plan['before_sha']:raise ValueError('교체 직전 파일 변경')
            target=Path(plan['target']);temp=target.with_name(target.name+'.swap-'+uuid.uuid4().hex[:8])
            try:shutil.copyfile(plan['staged'],temp);os.replace(temp,target)
            finally:temp.unlink(missing_ok=True)
            record['completed'].append(i);record['pending']=None
            if not compact:write_json(session/'session.json',record)
        for i,item in enumerate(cleanups):
            record['cleanup_pending']=i;write_json(session/'session.json',record)
            if digest(Path(item['path']).read_bytes())!=item['sha']:raise ValueError('정리 직전 옛 파일 내용이 바뀌었습니다.')
            Path(item['path']).unlink();record['cleanup_completed'].append(i);record['cleanup_pending']=None
            write_json(session/'session.json',record)
        record['state']='applied';write_json(session/'session.json',record)
    except Exception:
        record['state']='incomplete';write_json(session/'session.json',record)
        if compact:restore(catalog,session/'session.json')
        raise
    return session/'session.json'

def restore(catalog,session):
    guard_game_closed()
    catalog.ensure_current();path=Path(session);record=json.loads(path.read_text(encoding='utf-8'))
    if record['manifest_signature']!=catalog.signature or Path(record['dat']).resolve()!=catalog.dat:raise ValueError('다른 패치 또는 다른 설치 폴더의 백업입니다. 복원하지 않습니다.')
    todo=[]
    for p in record['plans']:
        actual=catalog.path(catalog.resolve(p['stable_name']))
        if actual.resolve()!=Path(p['target']).resolve():raise ValueError('백업 대상 경로가 일치하지 않습니다.')
        now=digest(actual.read_bytes())
        if now==p['before_sha']:continue
        if now!=p['after_sha']:raise ValueError('설치 파일이 추가로 변경되어 복원을 중단했습니다.')
        if digest(Path(p['backup']).read_bytes())!=p['before_sha']:raise ValueError('백업 무결성 검사 실패')
        todo.append((actual,p))
    for old in record.get('cleanups',[]):
        path_old=catalog.path({'hash':old['hash']})
        if old['hash'] in catalog.byhash or path_old.resolve()!=Path(old['path']).resolve():raise ValueError('옛 파일 경로가 현재 패치와 충돌합니다.')
        if path_old.exists() and digest(path_old.read_bytes())!=old['sha']:raise ValueError('옛 파일 위치에 다른 내용이 있어 복원을 중단했습니다.')
        if digest(Path(old['backup']).read_bytes())!=old['sha']:raise ValueError('옛 파일 백업 무결성 검사 실패')
    for actual,p in todo:
        temp=actual.with_name(actual.name+'.restore-'+uuid.uuid4().hex[:8])
        try:shutil.copyfile(p['backup'],temp);os.replace(temp,actual)
        finally:temp.unlink(missing_ok=True)
    for old in record.get('cleanups',[]):
        oldpath=Path(old['path']);oldpath.parent.mkdir(parents=True,exist_ok=True)
        if not oldpath.exists():
            temp=oldpath.with_name(oldpath.name+'.restore-'+uuid.uuid4().hex[:8])
            try:shutil.copyfile(old['backup'],temp);os.replace(temp,oldpath)
            finally:temp.unlink(missing_ok=True)
    record['state']='restored';write_json(path,record)
