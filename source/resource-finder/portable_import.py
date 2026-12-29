"""Copy a previous portable install's data before starting any workers."""
import json, os, shutil, tempfile, uuid, hashlib
from pathlib import Path

PREF=Path('settings/preferences.json')
FILES=('data/state/mod-library.json','data/state/dds-identities.json','data/state/specialk-installed.json',
       'data/cards/roots.json','data/cards/disabled.json','data/cards/index.json','data/cards/index-changes.json')
TREES=('data/leader-custom','data/cards/custom','data/backups','data/state/dds-faces','data/thumbs-v1')

def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))

def checksum(path):
    with path.open('rb') as fp:return hashlib.file_digest(fp,'sha256').digest()

def linked(p):
    return p.is_symlink() or getattr(p,'is_junction',lambda:False)()

def inventory(old,new):
    old,new=Path(old).resolve(),Path(new).resolve()
    if old.is_relative_to(new) or new.is_relative_to(old):raise ValueError('새 버전과 분리된 이전 앱 폴더를 지정하세요.')
    prefs=read(old/PREF)
    if not isinstance(prefs,dict) or 'mod_bundle_directory' not in prefs:raise ValueError('WB Swap 설정을 찾을 수 없습니다.')
    paths=[old/PREF]+[old/f for f in FILES if (old/f).is_file()]
    paths.extend((old/'data/cards').glob('wb-swap-cards-*.json'))
    for folder in TREES:
        base=old/folder
        if not base.exists():continue
        def fail(exc):raise exc
        for root,dirs,files in os.walk(base,onerror=fail):
            if Path(root).name=='undo' and 'journal.json' in files:raise ValueError('완료되지 않은 복구 기록을 먼저 확인하세요: '+root)
            if linked(Path(root)) or any(linked(Path(root)/d) for d in dirs):raise ValueError('연결된 하위 폴더는 가져올 수 없습니다.')
            paths.extend(Path(root)/f for f in files if Path(f).suffix.lower() in {'.bundle','.json','.dds','.png','.before','.orphan','.jpg','.webp'})
    for p in paths:
        if linked(p) or not p.resolve().is_relative_to(old):raise ValueError('외부 연결 파일: '+str(p))
    backup=(old/prefs.get('backup_directory','data/backups')).resolve()
    if not backup.is_relative_to(old/'data/backups') and (backup.is_relative_to(old) or not backup.is_dir()):
        raise ValueError('사용자 지정 백업 폴더의 위치를 확인하세요: '+str(backup))
    return [p.relative_to(old) for p in paths]

def copy_portable(old,new,files):
    old,new=Path(old).resolve(),Path(new).resolve()
    def rebase(v):
        if isinstance(v,dict):return {k:rebase(x) for k,x in v.items()}
        if isinstance(v,list):return [rebase(x) for x in v]
        if isinstance(v,str) and v.lower().replace('/','\\').startswith(str(old).lower()+'\\'):
            p=Path(v)
            if p.is_relative_to(old):return str(new/p.relative_to(old))
        return v
    with tempfile.TemporaryDirectory(dir=new,prefix='.migration-') as temp:
        stage=Path(temp)
        def validate(path):
            p=Path(path)
            local=stage/p.relative_to(new) if p.is_relative_to(new) else p
            if not local.is_file():raise ValueError('백업을 찾을 수 없습니다: '+str(path))
            return local
        for rel in files:
            src=old/rel;dst=stage/rel
            if rel.is_absolute() or '..' in rel.parts or not src.resolve().is_relative_to(old):raise ValueError('가져오기 경로 오류')
            dst.parent.mkdir(parents=True,exist_ok=True)
            if src.suffix.lower()=='.json':
                dst.write_text(json.dumps(rebase(read(src)),ensure_ascii=False,indent=2),encoding='utf8')
            else:
                shutil.copy2(src,dst)
                if checksum(dst)!=checksum(src):raise ValueError('복사 검증 실패: '+str(rel))
        prefs=read(stage/PREF)
        for lid,path in prefs.get('sessions',{}).items():
            record=read(validate(path))
            if record.get('leader_id',lid)!=lid:raise ValueError('리더 복원 기록 불일치: '+str(lid))
            for plan in record['plans']+record.get('cleanups',[]):
                if checksum(validate(plan['backup'])).hex()!=(plan.get('before_sha') or plan.get('sha')):
                    raise ValueError('리더 백업 검증 실패: '+str(lid))
        for file in (stage/'data/backups/cards').glob('*/session.json'):
            for plan in read(file)['plans']:
                validate(plan['backup'])
                if plan.get('first_backup'):validate(plan['first_backup'])
        # Never merge stale preferences or silently discard the current install.
        archive=new/('before-import-'+uuid.uuid4().hex[:8])
        prior=[];added=[]
        try:
            for name in ('data','settings'):
                if (new/name).exists():
                    archive.mkdir(exist_ok=True)
                    os.replace(new/name,archive/name);prior.append(name)
                if (stage/name).exists():
                    os.replace(stage/name,new/name);added.append(name)
        except Exception:
            for name in reversed(added):os.replace(new/name,stage/name)
            for name in reversed(prior):os.replace(archive/name,new/name)
            raise
        return archive if prior else None

def run_import(root,old,new,files):
    import tkinter as tk
    from tkinter import ttk
    from concurrent.futures import ThreadPoolExecutor
    window=tk.Toplevel(root)
    window.title('WB Swap')
    window.protocol('WM_DELETE_WINDOW',lambda:None)
    ttk.Label(window,text='이전 설정과 백업을 복사하고 확인하는 중입니다.').pack(padx=25,pady=20)
    progress=ttk.Progressbar(window,mode='indeterminate')
    progress.pack(fill='x',padx=25,pady=(0,20));progress.start()
    with ThreadPoolExecutor(max_workers=1) as worker:
        job=worker.submit(copy_portable,old,new,files)
        def poll():
            if job.done():window.destroy()
            else:window.after(100,poll)
        window.after(100,poll)
        root.wait_window(window)
        return job.result()

def offer(root,app_dir):
    from tkinter import messagebox,filedialog
    import ctypes
    new=Path(app_dir)
    force=bool(ctypes.windll.user32.GetAsyncKeyState(0x10)&0x8000)
    if not force:return
    root.withdraw()
    try:
        while True:
            folder=filedialog.askdirectory(parent=root,title='이전 WB Swap 실행 파일이 있는 폴더 선택',initialdir=new.parent)
            if not folder:return
            try:
                old=Path(folder).resolve()
                files=inventory(old,new)
                total=sum((old/p).stat().st_size for p in files)
                custom=sum(p.is_relative_to('data/cards/custom') for p in files)
                if total>shutil.disk_usage(new).free:raise ValueError('복사할 디스크 공간이 부족합니다.')
                note=f'{old}\n\n직접 지정한 이미지 {custom}개 · 전체 {total/1048576:,.1f} MB\n이전 폴더는 그대로 두고 현재 설정과 백업은 별도 보관합니다.\n외부 백업은 기존 위치를 계속 사용합니다.\n\n이전 앱을 닫은 뒤 확인을 누르세요.'
                if not messagebox.askokcancel('이전 설정 가져오기',note,parent=root):continue
                archive=run_import(root,old,new,files)
                messagebox.showinfo('가져오기 완료','설정과 백업을 확인했습니다.'+(f'\n기존 데이터 보관 위치\n{archive}' if archive else ''),parent=root)
                return
            except Exception as exc:
                if not messagebox.askretrycancel('이전 폴더 확인',str(exc),parent=root):return
    finally:root.deiconify()


def previous_install(exe_dir, dat):
    """Only consider a local WB Swap install for the same game."""
    exe_dir=Path(exe_dir)
    if (exe_dir/PREF).is_file():return exe_dir
    if not dat:return None
    matches=[]
    try:
        for old in exe_dir.parent.glob('WB_Swap_v*'):
            try:
                path=old/PREF
                if linked(old) or not path.is_file() or not any(old.glob('WB_Swap*.exe')):continue
                prefs=read(path)
                if (isinstance(prefs,dict) and prefs.get('resolved_game_dat_directory')
                        and Path(prefs['resolved_game_dat_directory']).resolve()==Path(dat).resolve()):
                    matches.append((path.stat().st_mtime_ns,old))
            except (OSError,ValueError,TypeError):continue
    except OSError:return None
    return max(matches)[1] if matches else None

def shared_storage(root,exe_dir):
    import wb_workflow as wf
    from tkinter import messagebox
    new=Path(os.environ['LOCALAPPDATA'])/'WB Swap'
    new.mkdir(parents=True,exist_ok=True)
    offer(root,new)
    if (new/PREF).exists():return new
    _,dat,_=wf.startup_installation({})
    old=previous_install(exe_dir,dat)
    if old and old.resolve()!=new.resolve():
        try:
            files=[f for f in inventory(old,new) if not f.is_relative_to('data/thumbs-v1')]
            if sum((old/p).stat().st_size for p in files)>shutil.disk_usage(new).free:
                raise ValueError('저장 공간이 부족합니다.')
            root.withdraw()
            run_import(root,old,new,files)
        except Exception as exc:
            messagebox.showerror('기존 데이터 보존',f'이전 데이터 복사를 완료하지 못했습니다.\n{old}\n{exc}\n원본은 유지됩니다. Shift를 누르고 다시 실행하면 직접 선택할 수 있습니다.',parent=root)
            raise SystemExit(1)
        finally:root.deiconify()
    return new
