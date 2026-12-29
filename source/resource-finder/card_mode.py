"""Card catalog, immutable original references, and direct texture transactions."""
import datetime, io, json, os, re, shutil, tempfile, uuid
from contextlib import contextmanager
from pathlib import Path
from dataclasses import dataclass
import core, card_dds
import resource_history
import google_crc32c
from PIL import Image, ImageOps

PREFIX='Assets/_Wizard2Resources/Card/Textures/'
ALL='전체 확장팩'
FLIP=Image.Transpose.FLIP_TOP_BOTTOM
FORMATS={25:98,10:71,12:77}

def read(path, default):
    return json.loads(path.read_text(encoding='utf8')) if path.exists() else default

def load_disabled(*paths):
    for path in paths:
        try:
            data=read(path,None)
            if isinstance(data,list) and all(isinstance(k,str) for k in data):return set(data)
        except (OSError,ValueError):continue
    return set()

def _installation_id(dat):
    return core.digest(os.path.normcase(str(dat)).encode())[:16]

def unpack(path,entry):
    env=core.load_bundle(path.read_bytes(),core.KNOWN_BASE,entry['key'])
    return env,core.objects(env,'Texture2D')[Path(entry['name']).name]

def dds_key(tex):
    length=((tex.m_Width+3)//4)*((tex.m_Height+3)//4)*(8 if tex.m_TextureFormat==10 else 16)
    if tex.m_TextureFormat not in FORMATS:raise ValueError('지원하지 않는 카드 텍스처')
    return '%08X.dds'%google_crc32c.value(bytes(tex.get_image_data()[:length]))

def metadata(catalog):
    raw=catalog.path(catalog.resolve('Master/mastermemory.bytes')).read_bytes()
    table,end=core.read_value(raw)
    def rows(k):return core.table(raw,end,table[k])
    labels=dict(rows('MasterTextLabel'))
    names={r[0]:labels.get(r[1]) for r in rows('CardText')}
    master={r[0]:r for r in rows('CardMaster')}
    pairs={}
    for name in catalog.byname:
        if not name.startswith(PREFIX):continue
        key=name[len(PREFIX):].removeprefix('HighFoil/')
        match=re.fullmatch(r'(\d{9,})(_(?:front|back))?',key)
        if not match:continue
        num=int(match[1]);suffix=match[2] or ''
        base=num-num%2
        row=master.get(num//10)
        if not row:continue
        title=names.get(base) or names.get(row[4]) or names.get(row[1]*10) or str(base)
        pack=labels.get('CPN_'+str(row[3])) or '기타'
        tag={'_front':' · 앞면','_back':' · 뒷면'}.get(suffix,'')
        slots=pairs.setdefault((row[3],base,suffix),(title+tag+(' · 프리미엄' if '/HighFoil/' in name else ''),pack,[None,None]))[2]
        slots[num%2]=key
    return [pairs[k] for k in sorted(pairs)]

def search(groups, query, pack=ALL):
    terms=query.casefold().split()
    result=[]
    for row in groups:
        name,p,slots=row
        if pack!=ALL and p!=pack:continue
        text=''.join((name+p+' '.join(filter(None,slots))).casefold().split())
        if all(word in text for word in terms):result.append(row)
    return result

@dataclass
class Slot:
    key:str
    entry:dict
    target:Path
    original:Path
    before:str
    pristine:str
    filename:str
    skin:Path|None=None
    @property
    def applied(self):return self.before!=self.pristine

def history(cat,roots):
    # Resolve each version back to the very first original, even after repeated edits.
    origins={}
    for root in roots:
        for path in sorted(Path(root).glob('*/session.json')):
            record=read(path,{})
            if Path(record.get('dat','')).resolve()!=cat.dat:continue
            for p in record['plans']:
                name=p['stable_name']
                if not name.startswith(PREFIX):continue
                local=path.parent/Path(p['backup']).name
                if p.get('restore_original'):continue
                identity=(name,Path(p['target']).name,p['after_sha'])
                if p.get('first_backup'):
                    origins[identity]=(p['first_sha'],Path(p['first_backup']))
                else:origins[identity]=(p['before_sha'],local)
    return origins

class PatchIndex:
    """Per-installation cache. Only a verified backup session proves ownership."""
    def __init__(self,cat,home,mod):
        self.dat=str(cat.dat)
        name='wb-swap-cards-'+_installation_id(cat.dat)+'.json'
        self.paths=[home/name,cat.dat.parent/'.wb-swap'/name]
        if mod and Path(mod).is_dir():self.paths.append(Path(mod)/'.wb-swap'/name)
        self.roots=set()
        self.records={}
        self.warnings=[]
        self.current=''
        for path in self.paths:
            try:
                data=read(path,{})
                if data.get('schema')!=1 or data.get('dat')!=self.dat:continue
                for root in data['backup_roots']:
                    folder=Path(root)
                    if folder.is_absolute() and not str(folder).startswith(chr(92)*2) and folder.name=='cards' and folder.is_dir():
                        self.roots.add(str(folder))
                if isinstance(data['cards'],dict) and data['saved']>self.current:
                    self.records=data['cards']
                    self.current=data['saved']
            except (OSError,ValueError,KeyError,TypeError,AttributeError):continue

    def save(self,cat,roots,records,log):
        now=datetime.datetime.now().astimezone().isoformat()
        data=dict(schema=1,dat=self.dat,manifest=cat.signature,saved=now,backup_roots=sorted(roots),cards=records)
        self.records=records
        self.warnings=[]
        for path in self.paths:
            try:core.write_json(path,data)
            except OSError as exc:
                self.warnings.append(str(path))
                log(f'카드 기록 저장 실패 · {path} · {exc}')

    def matches(self,s,source_sha):
        r=self.records.get(s.key)
        return (isinstance(r,dict) and r.get('resource')==s.entry['hash'] and
                r.get('source_sha')==source_sha and r.get('installed_sha')==s.before and
                r.get('original_sha')==s.pristine and r.get('filename')==s.filename)


class Library:
    pending_path=None
    _pending=frozenset()

    def __init__(self,cat,home,backup,mod='',sk='',log=lambda _:None):
        self.cat=cat
        self.home=Path(home)
        self.backup=Path(backup).resolve()/'cards'
        self.custom=self.home/'custom'
        self.disabled_mirror=Path(cat.dat).parent/'.wb-swap'/'cards-disabled.json'
        self.off=load_disabled(self.home/'disabled.json',self.disabled_mirror)
        self.pending_path=self.home/f'pending-{_installation_id(cat.dat)}.json'
        self._pending=load_disabled(self.pending_path)
        self.index=PatchIndex(cat,self.home,mod)
        self.roots=set(read(self.home/'roots.json',[]))|{str(self.backup)}|self.index.roots
        self.slots={};self.errors={}
        self.groups=metadata(cat)
        self.scan(cat,log)
        self.sources(mod,sk,log)

    def scan(self,cat,log):
        history_map=history(cat,self.roots)
        cache_path=self.home/'index.json'
        delta_path=self.home/'index-changes.json'
        def load_cache(path):
            try:
                data=read(path,{})
                return {k:v for k,v in data.items() if isinstance(v,dict) and {'stamp','before','pristine','filename'}<=v.keys()} if isinstance(data,dict) else {}
            except (OSError,ValueError):return {}
        cache=load_cache(cache_path)
        delta=load_cache(delta_path) if cache else {}
        cache.update(delta)
        changed={}
        keys=[key for _,_,pair in self.groups for key in pair if key]
        for i,key in enumerate(keys):
            if i%50==0:log(f'카드 원본 대조 중 · {i:,} / {len(keys):,}')
            try:
                entry=cat.resolve(PREFIX+key if PREFIX+key in cat.byname else PREFIX+'HighFoil/'+key)
                path=cat.path(entry)
                if not path.resolve().is_relative_to(cat.dat):raise ValueError('설치 경로 외부')
                stat=path.stat()
                stamp=[stat.st_size,stat.st_mtime_ns,str(path)]
                cached=cache.get(entry['hash'],{})
                same=cached.get('stamp')==stamp
                before=cached['before'] if same else core.digest(path.read_bytes())
                sha=before;original=path;seen=set()
                while (ref:=history_map.get((entry['name'],entry['hash'],sha))):
                    if sha in seen:raise ValueError('백업 기록 순환')
                    seen.add(sha)
                    sha,original=ref
                    if sha==cached.get('pristine') and cached.get('filename'):break
                original_stat=original.stat() if original!=path else stat
                backup_stamp=[str(original),original_stat.st_size,original_stat.st_mtime_ns,sha]
                if original!=path and cached.get('backup_stamp')!=backup_stamp and core.digest(original.read_bytes())!=sha:
                    raise ValueError('원본 백업 확인 필요')
                if original_stat.st_size!=entry['size']:raise ValueError('다른 패치 또는 원본 백업 누락')
                prior=self.index.records.get(key)
                if cached.get('pristine')==sha:
                    filename=cached['filename']
                elif (isinstance(prior,dict) and prior.get('original_sha')==sha and prior.get('resource')==entry['hash']
                      and re.fullmatch(r'[A-F0-9]{8}\.dds',str(prior.get('filename')))):
                    filename=prior['filename']
                else:filename=dds_key(unpack(original,entry)[1])
                row=dict(stamp=stamp,before=before,pristine=sha,filename=filename,backup_stamp=backup_stamp)
                if row!=cached:changed[entry['hash']]=row
                self.slots[key]=Slot(key,entry,path,original,before,sha,filename)
            except Exception as exc:self.errors[key]=str(exc)
        if not self.slots:raise ValueError('카드 원본을 읽을 수 없습니다. '+str(next(iter(self.errors.values()),'')))
        cat.ensure_current()
        try:
            if changed:
                delta.update(changed)
                if not cache or len(delta)>=256:
                    cache.update(delta)
                    delta_path.unlink(missing_ok=True)
                    core.write_json(cache_path,cache)
                else:core.write_json(delta_path,delta)
            unavailable=self.home/'unavailable.json'
            if not unavailable.exists() or read(unavailable,{})!=self.errors:core.write_json(unavailable,self.errors)
        except (OSError,ValueError) as exc:log('카드 캐시 저장 생략 · '+str(exc))

    def sources(self,mod,sk,log=lambda _:None):
        files={}
        if sk and Path(sk).is_dir():
            files={p.name.casefold():p for p in Path(sk).glob('*.dds') if p.is_file()}
        self.connected=set(files)
        files.update(card_dds.sources(mod))
        previous=resource_history.card_sources(self.cat,mod,self.slots,files,log)
        self.history_matches=set()
        for key,slot in self.slots.items():
            override=self.custom/(key+'.dds')
            slot.skin=override if override.exists() else files.get(slot.filename.casefold())
            if slot.skin is None and slot.entry['name'] in previous:
                slot.skin=previous[slot.entry['name']]
                self.history_matches.add(key)
        if self.history_matches:log(f'이전 목록으로 카드 DDS {len(self.history_matches)}개 연결')

    def toggle(self,key):
        self.set_enabled({key},key in self.off)

    def changed_keys(self) -> set[str]:
        """Only actionable user edits. Keep unavailable keys for a later refresh."""
        return {k for k in self._pending if (slot:=self.slots.get(k)) is not None
                and (slot.applied if k in self.off else slot.skin is not None)}

    def _save_pending(self,keys):
        if self.pending_path and keys!=self._pending:
            core.write_json(self.pending_path,sorted(keys))
            self._pending=keys

    @contextmanager
    def _edit_pending(self,keys,off=None):
        """Publish the queue before the edit, and undo it if the edit fails."""
        previous=self._pending
        updated=set(keys).union(previous)
        if off is not None and self.pending_path:
            for key in keys & off:
                slot=self.slots.get(key)
                if slot is not None and not slot.applied:
                    updated.discard(key)
        self._save_pending(updated)
        try:
            yield
        except BaseException:
            self._save_pending(previous)
            raise

    def _finish_pending(self,targets,log):
        # Even a fast index hit is a verified result. Never consume on a failed batch.
        if not self._pending:return
        try:self._save_pending(self._pending.difference(s.key for s in targets))
        except OSError as exc:
            self.index.warnings.append(str(self.pending_path))
            log(f'카드 변경 목록 저장 실패 · {exc}')

    def set_enabled(self,keys,enabled):
        updated=self.off.difference(keys) if enabled else self.off.union(keys)
        if updated!=self.off:
            with self._edit_pending(self.off ^ updated,updated):
                core.write_json(self.home/'disabled.json',sorted(updated))
            self.off=updated
            if getattr(self,'disabled_mirror',None):
                try:core.write_json(self.disabled_mirror,sorted(updated))
                except OSError:pass  # the shared profile remains authoritative

    def drop(self,key,path):
        slot=self.slots[key]
        _,tex=unpack(slot.original,slot.entry)
        raw=encode(Path(path),tex)
        dst=self.custom/(key+'.dds')
        dst.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.custom) as staging:
            tmp=Path(staging)/'new.tmp'
            previous=Path(staging)/'old.tmp'
            tmp.write_bytes(dds(tex,raw))
            with Image.open(tmp) as check:check.load()
            reactivate=key in self.off
            if reactivate and dst.is_file():shutil.copy2(dst,previous)
            with self._edit_pending({key}):
                os.replace(tmp,dst)
                if reactivate:
                    try:self.toggle(key)
                    except OSError:
                        if previous.exists():os.replace(previous,dst)
                        else:dst.unlink(missing_ok=True)
                        raise
        slot.skin=dst
        self.history_matches.discard(key)

    def targets(self,keys,restore=False):
        return [s for k,s in self.slots.items() if (keys is None or k in keys) and
                (s.applied if restore or k in self.off else s.skin is not None)]

    def apply(self,targets,restore=False,log=lambda _:None):
        cat=self.cat
        core.guard_game_closed()
        cat.ensure_current()
        self.home.mkdir(parents=True,exist_ok=True)
        core.write_json(self.home/'roots.json',sorted(self.roots))
        with tempfile.TemporaryDirectory(dir=self.home) as tmp:
            records=dict(self.index.records)
            now=datetime.datetime.now().astimezone().isoformat()
            plans=[]
            self.skipped=0
            touched=set()
            for i,s in enumerate(targets):
                if i%10==0:log(f'카드 패치 검증 · {i+1} / {len(targets)}')
                if s.target in touched or not s.target.resolve().is_relative_to(cat.dat):raise ValueError('카드 대상 중복 또는 경로 오류')
                touched.add(s.target)
                revert=restore or s.key in self.off
                if card_dds.fingerprint(s.target).hex()!=s.before:
                    raise ValueError(f'{s.key} 파일 변경 감지 · 카드 목록을 새로고침하세요.')
                if not revert:
                    source_sha=card_dds.fingerprint(s.skin).hex()
                    if self.index.matches(s,source_sha):
                        self.skipped+=1
                        continue
                    records[s.key]=dict(resource=s.entry['hash'],original_sha=s.pristine,installed_sha=s.before,
                                        source_sha=source_sha,filename=s.filename,verified=now)
                else:records.pop(s.key,None)
                if s.applied and card_dds.fingerprint(s.original).hex()!=s.pristine:
                    raise ValueError(f'{s.key} 원본 백업 변경 감지')
                stage=s.original if revert else Path(tmp)/(s.key+'.bundle')
                if not revert:
                    env,tex=unpack(s.original,s.entry)
                    if dds_key(tex)!=s.filename:raise ValueError('원본 카드가 바뀌었습니다.')
                    raw=encode(s.skin,tex)
                    if card_dds.fingerprint(s.skin).hex()!=source_sha:raise ValueError('처리 중 스킨 변경 · 다시 시도하세요.')
                    if s.applied and unpack(s.target,s.entry)[1].get_image_data()==raw:continue
                    if not s.applied and tex.get_image_data()==raw:continue
                    replace_stream(env,tex,raw)
                    stage.write_bytes(core.bundle.decrypt_bytes(env.file.save(packer='original'),core.KNOWN_BASE,s.entry['key']))
                    if unpack(stage,s.entry)[1].get_image_data()!=raw:raise ValueError('교체 텍스처 재검증 실패 '+s.key)
                after=core.digest(stage.read_bytes())
                if after==s.before:continue
                if not revert:records[s.key].update(installed_sha=after,applied=now)
                plans.append(dict(card_key=s.key,status='적용 준비 완료',stable_name=s.entry['name'],target=str(s.target),
                                  staged=str(stage),before_sha=s.before,after_sha=after,restore_original=revert,
                                  first_backup=str(s.original) if s.applied else '',first_sha=s.pristine,
                                  source=str(s.original if revert else s.skin)))
            if not plans:
                cat.ensure_current()
                self.index.save(cat,self.roots,records,log)
                self._finish_pending(targets,log)
                return 0,0
            log(f'카드 {len(plans)}개 백업 및 교체 중')
            if shutil.disk_usage(self.backup if self.backup.exists() else self.backup.parent if self.backup.parent.exists() else self.backup.anchor).free < sum(Path(p['target']).stat().st_size for p in plans)+16*1024*1024:
                raise ValueError('백업 폴더의 여유 공간을 확인하세요.')
            session=core.apply_plan(cat,plans,self.backup,compact=True)
            try:
                for p in plans:
                    if core.digest(Path(p['target']).read_bytes())!=p['after_sha']:raise ValueError('교체 후 검증 실패')
            except Exception:
                core.restore(cat,session)
                raise
            for i,p in enumerate(plans):
                slot=self.slots[p['card_key']]
                if not slot.applied:slot.original=Path(session).parent/f'{i:03}.before'
                slot.before=p['after_sha']
                if p['restore_original']:slot.original=slot.target
            self.index.save(cat,self.roots,records,log)
            self._finish_pending(targets,log)
            return len(plans),sum(p['restore_original'] for p in plans)

def replace_stream(env,tex,raw):
    from UnityPy.streams import EndianBinaryReader
    stream=tex.m_StreamData
    name=Path(stream.path).name
    old=env.file.files.get(name)
    if not old or stream.offset or len(raw)!=stream.size or old.bytes!=tex.get_image_data():
        raise ValueError('독립 카드 텍스처 형식이 아닙니다. '+tex.m_Name)
    new=EndianBinaryReader(raw);new.flags=old.flags
    env.file.files[name]=new

def dds(tex,data=None):
    import struct
    w,h=tex.m_Width,tex.m_Height
    fmt=FORMATS[tex.m_TextureFormat]
    size=((w+3)//4)*((h+3)//4)*(8 if fmt==71 else 16)
    count=max(1,tex.m_MipCount)
    head=[124,0xA1007,h,w,size,0,count]+[0]*11+[32,4,int.from_bytes(b'DX10','little')]+[0]*5
    head+=[0x401008 if count>1 else 0x1000,0,0,0,0,fmt,3,0,1,0]
    return b'DDS '+struct.pack('<36I',*head)+(tex.get_image_data() if data is None else data)

def upright(path):
    with Image.open(path) as image:
        if image.width*image.height>32000000:raise ValueError('이미지는 3,200만 픽셀 이하로 선택해주세요.')
        if image.format=='DDS':return image.convert('RGBA').transpose(FLIP)
        return ImageOps.exif_transpose(image).convert('RGBA')

def encode(path,tex):
    import struct
    if not path:raise ValueError('스킨 파일이 없습니다.')
    w,h=tex.m_Width,tex.m_Height
    fmt=FORMATS[tex.m_TextureFormat]
    length=len(tex.get_image_data())
    if path.suffix.lower()=='.dds':
        src=path.read_bytes()
        if src[:4]!=b'DDS ':raise ValueError('DDS 헤더 손상 · '+path.name)
        if (src[84:88]==b'DX10' and len(src)==148+length and
            struct.unpack_from('<I',src,128)[0] in (fmt,fmt+1) and
            struct.unpack_from('<II',src,12)==(h,w) and struct.unpack_from('<I',src,28)[0]==tex.m_MipCount and
            struct.unpack_from('<III',src,132)==(3,0,1)):
            return src[148:]
    import ispc_texcomp as codec
    image=upright(path).transpose(FLIP).resize((w,h),Image.Resampling.LANCZOS)
    profile=codec.BC7EncSettings.from_profile('alpha_fast')
    data=[]
    for _ in range(max(1,tex.m_MipCount)):
        frame=image
        if w%4 or h%4:
            frame=Image.new('RGBA',((w+3)//4*4,(h+3)//4*4))
            for x in range(0,frame.width,w):
                for y in range(0,frame.height,h):frame.paste(image,(x,y))
        surf=codec.RGBASurface(frame.tobytes(),frame.width,frame.height)
        if fmt==98:block=codec.compress_blocks_bc7(surf,profile)
        elif fmt==71:block=codec.compress_blocks_bc1(surf)[:frame.width*frame.height//2]
        else:block=codec.compress_blocks_bc3(surf)
        data.append(block)
        w,h=max(1,w//2),max(1,h//2)
        image=image.resize((w,h),Image.Resampling.BOX)
    result=b''.join(data)
    if len(result)!=length:raise ValueError('텍스처 크기 불일치 · '+path.name)
    return result

def card_image(slot,skin):
    if skin:return upright(slot.skin)
    return unpack(slot.original,slot.entry)[1].image.convert('RGBA')

def leader_images(item):
    import leader_override
    item=leader_override.effective(item)
    path=Path(item['source'])
    raw=path.read_bytes()
    if core.digest(raw)!=item['source_sha']:raise ValueError('스킨이 변경되었습니다. 다시 검색하세요.')
    if item.get('kind')=='dds':
        yield path.stem,upright(path),path
    else:
        env=core.load_bundle(raw,bytes.fromhex(item['base']),item['key'])
        for name,tex in core.objects(env,'Texture2D').items():
            yield name,tex.image.convert('RGBA'),tex

def export(folder,entries,fmt='png',log=lambda _:None):
    if fmt!="png":raise ValueError("PNG만 추출할 수 있습니다.")
    # Entries are (label, Slot, skin) for cards and item dictionaries for leaders.
    folder=Path(folder)
    folder.mkdir(parents=True,exist_ok=True)
    count=0;skipped=0
    def parts(entry):
        if isinstance(entry,dict):yield from leader_images(entry);return
        label,slot,skin=entry
        name=label+'_'+slot.key+('_스킨' if skin else '_원본')
        yield name,card_image(slot,skin),None
    for i,entry in enumerate(entries):
        if i%10==0:log(f'이미지 추출 중 · {i+1}/{len(entries)}')
        any_images=False
        for label,image,src in parts(entry):
            any_images=True
            stem=re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',label)[:105].strip('. ') or 'image'
            buf=io.BytesIO()
            image.convert('RGBA').save(buf,'PNG')
            ix=0
            while True:
                target=folder/(stem+(f'_{ix}' if ix else '')+'.'+fmt)
                try:
                    with target.open('xb') as f:f.write(buf.getvalue())
                    break
                except FileExistsError:ix+=1
            count+=1
        if not any_images:skipped+=1
    return count,skipped
