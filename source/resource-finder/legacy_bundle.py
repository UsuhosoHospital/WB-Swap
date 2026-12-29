import sys,json,struct,lzma,collections
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT/'deps'),str(ROOT)]
import lz4.block,UnityPy,bundle_support as b
UnityPy.config.FALLBACK_UNITY_VERSION='2022.3.21f1'
BASE=bytes.fromhex('532b4631e4a7b9473e7cfb')

def header(data):
    r=b.Reader(data);r.p=8;ver=r.u32();r.cstr();r.cstr();size=r.i64();ci=r.u32();ui=r.u32();flags=r.u32()
    if flags&0x200:r.align()
    off=len(data)-ci if flags&0x80 else r.p
    return off,ci,ui,flags&63

def decomp(comp,ui,ct):
    if ct in (2,3):return lz4.block.decompress(comp,uncompressed_size=ui)
    if ct==1:
        prop=comp[0];lc=prop%9;prop//=9;lp=prop%5;pb=prop//5
        return lzma.decompress(comp[5:],format=lzma.FORMAT_RAW,filters=[dict(id=lzma.FILTER_LZMA1,dict_size=int.from_bytes(comp[1:5],'little'),lc=lc,lp=lp,pb=pb)])
    if ct==0:return comp
    raise ValueError('compression')

def valid_info(info,ui):
    try:
        if len(info)!=ui or info[:16]!=bytes(16):return False
        rd=b.Reader(info);rd.p=16;n=rd.u32()
        if not 0<n<10000:return False
        total=0
        for _ in range(n):
            total+=rd.u32();rd.u32();flags=rd.u16()
            if flags&63 not in (0,1,2,3):return False
        count=rd.u32()
        if not 0<count<100:return False
        for _ in range(count):
            off=rd.i64();size=rd.i64();rd.u32();name=rd.cstr()
            if off<0 or size<0 or off+size>total or not name.startswith('CAB-'):return False
        return rd.p==len(info)
    except Exception:return False

def recover(data,templates):
    off,ci,ui,ct=header(data)
    if off<256:return None
    enc=data[off:off+ci]
    for tpl in templates.get(ct,[]) or templates.get(2,[]) if ct in (2,3) else templates.get(ct,[]):
        key=bytearray(8)
        for i in range(8):
            pos=off+i;key[pos&7]=enc[i]^BASE[(pos%88)>>3]^tpl[i]
        key=int.from_bytes(key,'little',signed=True)
        try:
            comp=b.decrypt_range(enc,BASE,key,off,len(enc));info=decomp(comp,ui,ct)
            if valid_info(info,ui):return key
        except Exception:pass
    # UnityFS's last node name usually ends with .resS + NUL. Recover
    # the remaining two per-file key bytes, accepting only a valid block table.
    suffix=b'.resS\0'
    if ct in (2,3) and ci>=8:
        stripped=bytes(v^BASE[((off+i)%88)>>3] for i,v in enumerate(enc))
        kb=bytearray(8);known=set()
        for i,v in enumerate(suffix,ci-len(suffix)):
            j=(off+i)&7;kb[j]=stripped[i]^v;known.add(j)
        missing=[j for j in range(8) if j not in known]
        mask=bytes(kb[(off+i)&7] for i in range(ci))
        fixed=int.from_bytes(stripped,'little')^int.from_bytes(mask,'little')
        masks=[[int.from_bytes(bytes(v if (off+i)&7==j else 0 for i in range(ci)),'little') for v in range(256)] for j in missing]
        for a in range(256):
            first=fixed^masks[0][a]
            for c in range(256):
                comp=(first^masks[1][c]).to_bytes(ci,'little')
                try:
                    info=decomp(comp,ui,ct)
                    if valid_info(info,ui):
                        kb[missing[0]]=a;kb[missing[1]]=c
                        return int.from_bytes(kb,'little',signed=True)
                except Exception:pass
    return None

