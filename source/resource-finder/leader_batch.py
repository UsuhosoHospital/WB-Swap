"""Failure recovery for a single leader operation, across game and DDS roots."""
import json, os, shutil, uuid
from pathlib import Path
import core, card_dds, specialk_mods

def sha(path):
    return card_dds.fingerprint(path).hex() if path.exists() else None

def check_owner(cat, lid, record):
    if record.get('leader_id',lid)!=lid or any(cat.leader(p['stable_name'])[0]!=lid for p in record['plans']):
        raise ValueError(f'{lid} 리더와 백업의 대상이 다릅니다.')

def retain_original(cat,lid,subset,previous):
    """Keep the original across variant switches and partial re-applies."""
    if not previous or not Path(previous).is_file():return
    old=json.loads(Path(previous).read_text(encoding='utf-8'))
    if old.get('manifest_signature')!=cat.signature or Path(old['dat']).resolve()!=cat.dat or old.get('state')!='applied':return
    check_owner(cat,lid,old)
    current={p['stable_name']:p for p in subset['plans']}
    for prev in old['plans']:
        new=current.get(prev['stable_name'])
        if new:
            if new['before_sha']!=prev['after_sha'] or new['target']!=prev['target']:continue
        elif sha(cat.path(cat.resolve(prev['stable_name'])))!=prev['after_sha']:continue
        if sha(Path(prev['backup']))!=prev['before_sha']:raise ValueError('이전 원본 백업 검증 실패')
        if new:new.update(before_sha=prev['before_sha'],backup=prev['backup'])
        else:subset['plans'].append(prev)
    paths={p['path'] for p in subset['cleanups']}
    subset['cleanups'].extend(p for p in old.get('cleanups',[]) if p['path'] not in paths)

class Batch:
    def __init__(self,root):
        self.root=Path(root).resolve()/('leaders-'+uuid.uuid4().hex[:12])
        self.undo=self.root/'undo'
        self.entries={}
    def add(self,path,before,after,metadata=False):
        p=Path(path)
        if p.is_symlink():raise ValueError('링크된 파일은 교체할 수 없습니다: '+str(p))
        p=p.resolve()
        if p in self.entries:raise ValueError('중복 적용 대상: '+str(p))
        self.entries[p]=dict(path=str(p),before=before,after=after,metadata=metadata)
    def collect(self,plans,restores,dds,cards):
        for p in plans:
            if p['status']=='적용 준비 완료':self.add(p['target'],p['before_sha'],p['after_sha'])
            if p.get('cleanup'):
                c=p['cleanup'];self.add(c['path'],c['sha'],None)
        for path,record,todo in restores.values():
            self.add(path,sha(path),None,True)
            for target,p in todo:self.add(target,p['after_sha'],p['before_sha'])
            for old in record.get('cleanups',[]):
                if not Path(old['path']).exists():self.add(old['path'],None,old['sha'])
        if dds:
            ledger=specialk_mods.ledger_path()
            self.add(ledger,sha(ledger),None,True)
        for plan in dds:
            for op in plan['ops']:
                self.add(op['target'],op['before'],op.get('after'))
                if plan['leader_id']=='1007' and op['action']=='delete':
                    arch=specialk_mods.disabled_archive('1007')/op['name']
                    if arch.exists():
                        if sha(arch)!=op['before']:raise ValueError('기존 드라이첸 백업이 다릅니다.')
                    else:self.add(arch,None,op['before'])
        for src,dst,digest,before in cards:
            if digest!=before:self.add(dst,before.hex() if before else None,digest.hex())
    def __enter__(self):
        if not self.entries:return self.root
        self.undo.mkdir(parents=True)
        try:
            for i,(path,e) in enumerate(self.entries.items()):
                if e['before'] is None:
                    if path.exists():raise ValueError('검사 이후 파일 생성: '+str(path))
                    continue
                backup=self.undo/str(i)
                # All tracked files are atomically replaced or unlinked, never edited in place.
                core.studio_store.protect_file(path,backup)
                if sha(backup)!=e['before']:raise ValueError('일괄 작업 전 파일 변경: '+str(path))
                e['backup']=backup.name
            core.write_json(self.undo/'journal.json',list(self.entries.values()))
        except Exception:
            shutil.rmtree(self.undo,ignore_errors=True)
            raise
        return self.root
    def __exit__(self,kind,error,tb):
        if not self.entries:return
        failed=[]
        if error is not None:
            for path,e in reversed(self.entries.items()):
                try:
                    now=sha(path)
                    if now==e['before']:continue
                    if not e['metadata'] and now!=e['after']:raise ValueError('외부 변경: '+str(path))
                    if e['before'] is None:path.unlink()
                    else:
                        temp=path.with_name(path.name+'.undo-'+uuid.uuid4().hex[:8])
                        try:
                            shutil.copy2(self.undo/e['backup'],temp)
                            if sha(temp)!=e['before']:raise ValueError('복구본 검증 실패: '+str(path))
                            os.replace(temp,path)
                        finally:temp.unlink(missing_ok=True)
                except Exception as exc:failed.append(str(exc))
            for file in self.root.glob('*/*.json'):
                if file.parent==self.undo or file.name=='leader-sessions.json':continue
                try:
                    data=json.loads(file.read_text(encoding='utf-8'))
                    data['state']='rollback_incomplete' if failed else 'rolled_back'
                    core.write_json(file,data)
                except Exception as exc:failed.append(str(exc))
        if failed:raise RuntimeError(f'{error}\n일부 복구 실패. 복구 기록 보존: {self.undo}\n'+failed[0]) from error
        shutil.rmtree(self.undo,ignore_errors=True)
        try:self.root.rmdir()
        except OSError:pass
        if error is not None:raise RuntimeError(f'{error}\n일괄 변경을 작업 전 상태로 되돌렸습니다.') from error

