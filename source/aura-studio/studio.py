"""Local resource readers and verified per-leader storage. One session per editor process."""
import base64, hashlib, io, sys, os, json, threading, tempfile, re, struct
from collections import OrderedDict
from concurrent.futures import Future
from pathlib import Path
from functools import lru_cache
FROZEN=getattr(sys,'frozen',False)
ROOT=Path(sys._MEIPASS)/'aura-studio' if FROZEN else Path(__file__).resolve().parent
if not FROZEN:sys.path.insert(0,str(ROOT.parent/'resource-finder'))
import core,leader_ui,wb_workflow as wf
import mod_slots,studio_save,studio_cache
from mod_slots import preferences as _preferences, configured_dat as _configured_dat

# Defaults allow isolated asset probes to use the pure readers. Launching the
# actual studio binds an explicit leader, installation and storage context.
lid='1605'
leader={'id':lid,'name':''}
ids={lid}
variants=[]
slot_error=''
_session=None

def configure(leader_id, *, testing=False):
 global lid, leader, ids, variants, slot_error, _session, test_folder
 context=(str(leader_id),bool(testing))
 if _session is not None:
  if context!=_session:raise RuntimeError('리더마다 별도의 작업실 창을 열어 주세요.')
  return
 record=next((c for c in leader_ui.load_leaders() if c['id']==context[0]),None)
 if not record: raise ValueError('리더 번호를 확인하세요.')
 lid,leader,ids=context[0],record,{context[0]}
 if FROZEN:
  core.APP_DIR=mod_slots.profile()
  core.HOME=core.APP_DIR/'data'
 if testing:
  test_folder=tempfile.TemporaryDirectory(prefix='studio-native-')
  studio_save.ROOT=Path(test_folder.name)
 originals.cache_clear()
 catalog.cache_clear()
 try:
  variants=mod_slots.variants(lid,catalog)
  slot_error=''
 except (OSError,ValueError,TypeError,KeyError) as exc:
  variants=[];slot_error=str(exc)
 _session=context

def read(p,default):
 try:return json.loads(p.read_text(encoding='utf-8-sig'))
 except (OSError,ValueError):return default
def _delete_token(n,rev):
 try:
  return studio_save.delete_token(lid,n,variants,rev)
 except (OSError,ValueError,KeyError):
  return ''

def _worker_count(cores,available=None):
 # Leave room for the renderer and for RGBA copies of large atlases.
 count=max(2,min(6,cores//2))
 if available is not None:count=min(count,max(1,(available>>30)-1))
 return count

def _worker_budget():
 # No dependency on psutil or a startup subprocess. On Windows count
 # RelationProcessorCore records, not SMT threads.
 cores=max(1,(os.cpu_count() or 4)//2)
 available=None
 if sys.platform=='win32':
  import ctypes
  kernel=ctypes.windll.kernel32
  size=ctypes.c_uint32()
  kernel.GetLogicalProcessorInformationEx(0,None,ctypes.byref(size))
  data=ctypes.create_string_buffer(size.value)
  if size.value and kernel.GetLogicalProcessorInformationEx(0,data,ctypes.byref(size)):
   pos=count=0
   while pos+8<=size.value:
    kind,length=struct.unpack_from('<II',data,pos)
    if length<8:break
    if kind==0:count+=1
    pos+=length
   if pos==size.value and count:cores=count
  # MEMORYSTATUSEX starts with length, load, total and available physical bytes.
  memory=ctypes.create_string_buffer(64)
  struct.pack_into('<I',memory,0,len(memory))
  if kernel.GlobalMemoryStatusEx(memory):available=struct.unpack_from('<Q',memory,16)[0]
 return _worker_count(cores,available)

WORKERS=_worker_budget()
_work_slots=threading.BoundedSemaphore(WORKERS)

def info():
 revisions,descriptions,errors=studio_save.slot_summary(lid)
 slots=[]
 for n,v in enumerate(variants,1):
  try:slots.append(mod_slots.describe(v,lid))
  except (OSError,ValueError,KeyError,TypeError) as exc:
   slots.append([])
   if n not in revisions:errors[n]=f'{n}번 모드 확인 필요 · {exc}'
 imported=[i+1 for i,rows in enumerate(slots) if rows]
 for n in set(revisions)|set(errors):
  while len(slots)<n:slots.append([])
  slots[n-1]=descriptions.get(n,[])
 tokens={n:token for n in set(imported)|set(revisions) if n not in errors and (token:=_delete_token(n,revisions.get(n,'')))}
 requested=os.environ.get('WB_STUDIO_SLOT','')
 selected=int(requested) if re.fullmatch('[1-5]',requested) else 0
 return dict(leader=leader,cli=False,slots=slots,selectedSlot=selected,recycleBin=True,deleteTokens=tokens,imported=imported,revisions=revisions,slotErrors=errors,slotError=slot_error or ' · '.join(errors.values()),cacheWarning=mod_slots.cache_warning(),workers=WORKERS,analysisCache=True)

@lru_cache
def catalog():
 dat=_configured_dat(_preferences())
 # No archiving or manifest changes from the studio.
 return core.Catalog.scan(dat,manifest=core.find_manifest(dat))

def _content_id(data):
 return base64.b32encode(data).decode().rstrip('=')

@lru_cache
def originals():
 prefixes=('Battle/Textures/LeaderSkin','Card/Header/log_leader_', 'Prefabs/LeaderSkin/', 'UI/ArtCollection/Textures/LeaderConfront/', 'UI/ClassChar/', 'UI/Deck/utx_tex_deck_set_leader_', 'UI/LeaderSkinThumbnail/')
 result=[]
 for name in catalog().byname:
  if not name.startswith(prefixes) or not re.search('_'+lid+r'(?:_|$)',name):continue
  base=name.split('/')[-1]
  if name.startswith('Prefabs/') and base not in ('class_'+lid,'vs_'+lid):continue
  if name.startswith('UI/ClassChar/') and 'leader_' not in base:continue
  kind=base.split('_')[0] if name.startswith('Prefabs/') else 'portrait' if base=='utx_pict_leader_'+lid+'_00' else 'still' if base=='vs_'+lid+'_left' else 'image'
  result.append(dict(resource=name,name=base,kind=kind,custom=False))
 return result
_backup_lock=threading.Lock()


def _stamp(path):
 try:
  info=path.stat()
  return info.st_ino,info.st_mtime_ns,info.st_size
 except OSError:return None


@lru_cache(maxsize=4)
def _backup_index(root,dat,session,stamp):
 # Index each manifest only once for a wave of concurrent game resource reads.
 # This is a hint; _verified_from still verifies the full manifest content ID.
 manifests=[session] if session else []
 if root.is_dir():manifests.extend(root.rglob('session.json'))
 found={}
 for manifest in dict.fromkeys(manifests):
  if not manifest.resolve().is_relative_to(root):continue
  record=read(manifest,{})
  if not isinstance(record,dict) or not record.get('dat'):continue
  if Path(record['dat']).resolve()!=dat:continue
  for plan in record.get('plans',[]):
   if not isinstance(plan,dict) or not plan.get('stable_name'):continue
   if not plan.get('target') or not plan.get('backup'):continue
   path=Path(plan['backup']).resolve()
   if path.is_relative_to(root):
    key=plan['stable_name'],Path(plan['target']).resolve()
    found.setdefault(key,[]).append(path)
 return {k:tuple(dict.fromkeys(paths)) for k,paths in found.items()}


def _backup_files(cat,entry):
 prefs=_preferences()
 home=mod_slots.profile()
 root=Path(prefs.get('backup_directory') or home/'data/backups')
 if not root.is_absolute():root=home/root
 root=root.resolve()
 session=(prefs.get('sessions') or {}).get(lid)
 session=Path(session) if isinstance(session,str) and session else None
 stamp=(_stamp(root),_stamp(session) if session else None)
 key=entry['name'],cat.path(entry).resolve()
 seen=set()
 for attempt in (0,1):
  # A new nested session or a repaired old backup may not change the root stamp.
  # Invalidate only on a miss, never when a verified backup already satisfied the read.
  with _backup_lock:
   if attempt:_backup_index.cache_clear()
   paths=_backup_index(root,cat.dat,session,stamp).get(key,())
  for path in paths:
   if path not in seen and path.resolve()==path:
    seen.add(path)
    yield path

def _verified_from(cat,entry):
 # The exact content ID in this installation's current manifest must match.
 def paths():
  yield cat.path(entry)
  yield from _backup_files(cat,entry)
 for path in paths():
  try:
   if path.stat().st_size!=entry['size']:continue
   raw=path.read_bytes()
  except OSError:continue
  if _content_id(hashlib.md5(raw).digest())==entry['hash']:return raw
 raise ValueError('선택한 설치 폴더와 해당 백업에서 확인된 원본이 없습니다 · '+entry['name'])

def _source(name):
 cat=catalog()
 entry=cat.resolve(name)
 return _verified_from(cat,entry),entry,cat

def verified_bundle(name):
 raw,entry,_=_source(name)
 return raw,entry

def rawasset(name,*,with_entry=False):
 raw,entry=verified_bundle(name)
 env=core.load_bundle(raw,core.KNOWN_BASE,entry['key'])
 return (env,entry) if with_entry else env
def png(im):
 out=io.BytesIO();im.save(out,'PNG',compress_level=2);return out.getvalue()
lock=threading.Lock()
def load_motion(key):
 raw,entry,cat=_source('Prefabs/LeaderSkin/'+key)
 return _resolve_motion(key,raw,entry,cat)[0]

def _motion_files(env,key):
 data={n:core.script_bytes(t) for n,t in core.objects(env,'TextAsset').items() if n in [key+'.skel',key+'.atlas']}
 if len(data)!=2:return None
 textures=core.objects(env,'Texture2D')
 if key not in textures:return None
 for n,t in textures.items():
  if n==key or n.startswith(key+'_') and 'bg' not in n:data[n+'.png']=png(t.image)
 return data

def _dependencies(cat,entry):
 ids=set(entry.get('all_deps') or ())
 # Timeline names vary by build. Only follow same-manifest asset references.
 for dep in cat.entries:
  if (dep.get('asset_id') in ids and dep['name'].startswith('Battle/Timeline/')
      and dep.get('category')==entry.get('category')):
   yield dep

def _resolve_motion(key,raw,entry,cat):
 data=_motion_files(core.load_bundle(raw,core.KNOWN_BASE,entry['key']),key)
 if data:return data,None
 for dep in _dependencies(cat,entry):
  try:
   src=_verified_from(cat,dep)
   data=_motion_files(core.load_bundle(src,core.KNOWN_BASE,dep['key']),key)
   if data:return data,dep
  except (OSError,ValueError,KeyError):continue
 raise ValueError('원본과 연결된 파일에서 모션 세트를 찾을 수 없습니다 · '+key)

def pack(files):
 buf=io.BytesIO()
 for n,b in files.items():
  k=n.encode();buf.write(struct.pack('<II',len(k),len(b))+k+b)
 return buf.getvalue()
# Each worker owns its UnityPy environment, readers and images. Publish only
# immutable bytes, their digest and the read-only manifest entry of a dependency.
_cache_lock=threading.Lock()
_cached=OrderedDict()
_inflight={}
_cache_bytes=0
_CACHE_LIMIT=112*1024*1024

def cached_response(key,produce,*,lookup_only=False,cat=None,retain=True,include_dependency=False):
 global _cache_bytes
 # Never wait on a decode, input verification or another request under the LRU lock.
 while True:
  with _cache_lock:
   hit=_cached.get(key)
   if hit is None:
    if lookup_only:return None
    future=_inflight.get(key)
    owner=future is None
    if owner:_inflight[key]=future=Future()
    break
   _cached.move_to_end(key)
  if hit[2]:
   try:_verified_from(cat,hit[2])
   except (ValueError,OSError):
    # A linked timeline changed. Retry resolution, possibly from another bundle.
    with _cache_lock:
     if _cached.get(key) is hit:
      _cache_bytes-=len(_cached.pop(key)[0])
    continue
  return hit[1] if lookup_only else hit if include_dependency else hit[:2]
 if not owner:
  result=future.result()
  return result if include_dependency else result[:2]
 try:
  with _work_slots:
   data,dependency=produce()
   result=data,core.digest(data),dependency
  with _cache_lock:
   if retain and len(data)<=_CACHE_LIMIT and not (key[0]=='fit' and data==b'{}'):
    while _cached and (_cache_bytes+len(data)>_CACHE_LIMIT or len(_cached)>=80):
     _cache_bytes-=len(_cached.popitem(last=False)[1][0])
    _cached[key]=result
    _cache_bytes+=len(data)
   del _inflight[key]
 except BaseException as exc:
  with _cache_lock:del _inflight[key]
  future.set_exception(exc)
  raise
 future.set_result(result)
 return result if include_dependency else result[:2]

def game_response(row,packed=True,lookup_only=False,*,include_dependency=False):
 name=row['resource']
 # rawasset validates bundle hashes, including fallback to a clean copy.
 # The same check on a warm request also detects changes to a running game.
 raw,entry,cat=_source(name)
 key=('game',name,entry['hash'],entry['key'],packed,cat.signature)
 def decode():
  if row['kind'] in ('class','vs'):
   files,dependency=_resolve_motion(row['name'],raw,entry,cat)
   return pack(files),dependency
  env=core.load_bundle(raw,core.KNOWN_BASE,entry['key'])
  textures=core.objects(env,'Texture2D')
  texture=textures.get(row['name']) or next(iter(textures.values()))
  image=png(texture.image)
  return (pack({'input.png':image}) if packed else image),None
 return cached_response(key,decode,lookup_only=lookup_only,cat=cat,include_dependency=include_dependency)

def mod_response(item,lookup_only=False):
 def signature():
  mod_slots.original(item)
  overlay=mod_slots.leader_override.location(item)
  try:revision=core.digest(overlay.read_bytes())
  except FileNotFoundError:revision=None
  return ('mod',item['stable_name'],item['source_sha'],item.get('key'),item.get('base'),revision)
 key=signature()
 def decode():
  data=pack(mod_slots.assets(item,png))
  if signature()!=key:raise ValueError('파일이 변경되었습니다. 다시 불러오세요.')
  return data,None
 return cached_response(key,decode,lookup_only=lookup_only)

# Saved rows are already encoded. Track the returned digest without retaining a
# second copy in memory. A new on-disk revision has a different key.
_saved_versions=OrderedDict()
def saved_response(n,revision,i,lookup_only=False):
 key=(n,revision,i)
 with _cache_lock:
  previous=_saved_versions.get(key)
 if lookup_only and previous is None:return None
 def read_saved():
  return pack(studio_save.assets(leader['id'],n,i)),None
 data,version=cached_response(('saved',*key),read_saved,retain=False)
 if lookup_only:return previous if previous==version else None
 with _cache_lock:
  _saved_versions[key]=version
  _saved_versions.move_to_end(key)
  if len(_saved_versions)>256:_saved_versions.popitem(last=False)
 return data,version

def manifest(rows,scope,items=None,n=None,revision=None):
 # Limit content validation to plausible hits. A cold file list should not
 # open any textures. Never annotate shared originals() or describe() rows.
 with _cache_lock:
  warm={k[1] for k in _cached if k[0]==scope}
 result=[]
 for i,row in enumerate(rows):
  version=None
  try:
   if scope=='saved':
    version=saved_response(n,revision,i,lookup_only=True)
   elif row['resource'] in warm:
    if scope=='game':version=game_response(row,lookup_only=True)
    else:version=mod_response(items[i],lookup_only=True)
  except (ValueError,OSError,IndexError,KeyError):
   # Preserve partial selection. The individual GET reports the actual error.
   pass
  result.append(dict(row,version=version))
 return result

def _optional_cache(operation,*args):
 # A corrupt, full or unavailable metadata store must not block editing.
 try:return operation(*args)
 except Exception:return None

def match_response(ref,src):
 def compute():
  hit=_optional_cache(studio_cache.read_fit,ref,src)
  if hit is not None and studio_cache.valid_fit(hit):
   return json.dumps(hit,allow_nan=False).encode(),None
  try:
   import feature_fit
   result=feature_fit.match(ref,src)
  except (ImportError,OSError):result={}
  if not studio_cache.valid_fit(result):return b'{}',None
  _optional_cache(studio_cache.write_fit,ref,src,result)
  return json.dumps(result,allow_nan=False).encode(),None
 return cached_response(('fit',core.digest(ref),core.digest(src)),compute)[0]
