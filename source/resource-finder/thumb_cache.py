"""Small display previews only. Full view, export and patch never read these."""
import hashlib, os, threading, uuid
from pathlib import Path
from PIL import Image

LIMIT=128*1024*1024
class Thumbs:
    def __init__(self,folder,limit=LIMIT):
        self.folder=Path(folder)
        self.limit=limit
        self.lock=threading.Lock()
        self.remaining=0

    def get(self,identity,size,decode):
        path=None
        bounds=size if isinstance(size,tuple) else (size,size)
        try:
            key=identity() if callable(identity) else identity
            digest=hashlib.sha256(repr((key,size)).encode()).hexdigest()
            path=self.folder/(digest+'.png')
            if path.is_file():
                with Image.open(path) as im:
                    if im.width<=bounds[0] and im.height<=bounds[1]:return im.convert('RGBA')
        except (OSError,ValueError,Image.DecompressionBombError):
            pass
        image=decode()
        image.thumbnail(bounds,Image.Resampling.BILINEAR)
        if path is None:return image
        try:
            self.folder.mkdir(parents=True,exist_ok=True)
            temp=path.with_suffix('.'+uuid.uuid4().hex+'.tmp')
            try:image.save(temp,format='PNG',compress_level=1);os.replace(temp,path)
            finally:temp.unlink(missing_ok=True)
            with self.lock:
                if self.remaining<path.stat().st_size:
                    self.remaining=self.prune()
                else:self.remaining-=path.stat().st_size
        except OSError:pass
        return image

    def prune(self):
        files=[]
        for p in self.folder.glob('*.png'):
            if len(p.stem)!=64 or not all(c in '0123456789abcdef' for c in p.stem):continue
            st=p.stat();files.append((st.st_mtime_ns,p,st.st_size))
        total=sum(row[2] for row in files)
        if total>=self.limit:
            for _,p,size in sorted(files):
                p.unlink(missing_ok=True);total-=size
                if total<self.limit*.85:break
        return self.limit-total

def card_key(slot,skin):
    if not skin:return ('original',slot.key,slot.pristine)
    p=Path(slot.skin)
    stat=p.stat()
    return ('skin',str(p),stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns,stat.st_ino)

