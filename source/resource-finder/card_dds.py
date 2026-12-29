from pathlib import Path
import hashlib,os,shutil,time,uuid

FOLDER='dds_for_specialK'
THRESHOLD=100

def reserved(path,base):
    return path.relative_to(base).parts[0].casefold()==FOLDER.casefold()

def fingerprint(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f,'sha256').digest()

def known_leaders():
    import json,leader_ui
    path=leader_ui.ASSETS/'dds-known-files.json'
    if not path.is_file():return {}
    return {name.casefold():rec for name,rec in json.loads(path.read_text(encoding='utf8')).items()}

def sources(base,*,leaders_only=False):
    if not base:return {}
    folder=Path(base)/FOLDER
    if not folder.is_dir():return {}
    files={};known=known_leaders()
    for p in folder.rglob('*'):
        if p.suffix.lower()!='.dds' or not p.is_file():continue
        if not p.resolve().is_relative_to(folder.resolve()):raise ValueError('외부 DDS 링크: '+p.name)
        name=p.name.casefold()
        # Mixed nanaba packs may include leader DDS. Only exact matches leave
        # the generic copy list, so a disabled leader cannot be copied back in.
        verified=name in known and fingerprint(p).hex()==known[name]['sha256']
        if verified!=leaders_only:continue
        if name in files:raise ValueError('일반 DDS 파일명 중복: '+p.name)
        files[name]=p
    return files

def matches(src,dst):
    return dst.is_file() and not dst.is_symlink() and src.stat().st_size==dst.stat().st_size and fingerprint(src)==fingerprint(dst)

def installed(base,root):
    if not root or not Path(root).is_dir():return False
    try:
        files=sources(base)
        if len(files)<THRESHOLD:return False
        count=0
        for src in files.values():
            if matches(src,Path(root)/src.name):count+=1
            if count>=THRESHOLD:return True
    except (OSError,ValueError):pass
    return False

def prepare(base,root,protected):
    files=sources(base)
    if not files:return []
    if not root:raise ValueError('일반 DDS를 복사하려면 Special K 폴더를 지정해주세요.')
    dest=Path(root).resolve()
    if dest.exists() and not dest.is_dir():raise ValueError('Special K 폴더 경로를 확인해주세요.')
    blocked={x.casefold() for x in protected}
    plan=[]
    for key,src in files.items():
        dst=dest/src.name
        if key in blocked:raise ValueError('리더 스킨과 일반 DDS 파일명 충돌: '+src.name)
        if dst.is_symlink() or dst.resolve().parent!=dest or src.resolve()==dst.resolve() or (dst.exists() and not dst.is_file()):
            raise ValueError('일반 DDS 대상 경로 확인 필요: '+src.name)
        sha=fingerprint(src)
        before=fingerprint(dst) if dst.exists() else None
        plan.append((src,dst,sha,before))
    return plan

def apply(plan,backup):
    copied=0
    for src,dst,sha,before in plan:
        if dst.is_symlink() or dst.resolve().parent!=dst.parent or (fingerprint(dst) if dst.exists() else None)!=before:
            raise ValueError('검사 이후 Special K 파일 변경: '+dst.name)
        if before==sha:continue
        dst.parent.mkdir(parents=True,exist_ok=True)
        temp=dst.with_name('.'+uuid.uuid4().hex+'.tmp')
        try:
            shutil.copyfile(src,temp)
            if fingerprint(temp)!=sha:raise ValueError('일반 DDS 원본 변경: '+src.name)
            if before:
                save=Path(backup)/'specialk-cards'/uuid.uuid4().hex/dst.name
                save.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(dst,save)
                if fingerprint(save)!=before:raise ValueError('DDS 백업 오류: '+dst.name)
            os.replace(temp,dst)
            copied+=1
        finally:temp.unlink(missing_ok=True)
    return dict(copied=copied,total=len(plan),active=len(plan)>=THRESHOLD)
