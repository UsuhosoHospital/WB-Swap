"""Versioned, immutable studio saves. Only an atomic current.json makes a save active."""
import io
import hashlib
from contextlib import contextmanager
from concurrent.futures import CancelledError
import json
import os
import re
import shutil
import struct
import time
import uuid
from pathlib import Path

import core
import card_mode
import mod_slots
import studio_store as store
from studio_store import required_files as _required
from PIL import Image, ImageOps

ROOT = None  # temporary directory in tests


class _SaveControl:
    """All callbacks finish before the active slot pointer can change."""
    def __init__(self, cancel, progress, begin_commit):
        self.cancel = cancel
        self.progress = progress
        self.begin_commit = begin_commit
        self.last = -1
        self.message = ''
        self.start = self.span = 0

    def check(self):
        if self.cancel is not None:
            stopped = self.cancel() if callable(self.cancel) else self.cancel.is_set()
            if stopped:
                raise CancelledError('저장을 취소했습니다.')

    def report(self, value, message):
        self.check()
        value = min(99, max(self.last, int(value)))
        if self.progress and (value != self.last or message != self.message):
            self.progress(value, message)
            self.last, self.message = value, message
            self.check()

    def resource(self, index, total, name):
        self.span = 66 / total
        self.start = 9 + index * self.span
        self.report(self.start, f'저장 파일 준비 {index+1}/{total} · {name}')

    def encoding(self, fraction):
        self.report(self.start + self.span * 0.9 * fraction, self.message)

    def fence(self):
        self.check()
        if self.begin_commit is not None:
            self.begin_commit()


def _root():
    if ROOT is not None:
        return Path(ROOT).resolve()
    mod = mod_slots.preferences().get('mod_bundle_directory')
    if not mod or not Path(mod).is_dir():
        return None
    mod = Path(mod).resolve()
    root = mod / '.wb-swap/leader-studio'
    if root.resolve() != root:
        raise ValueError('작업실 저장 경로에 연결된 폴더가 있습니다.')
    return root


def _slot(lid, n):
    if not re.fullmatch(r'\d{4}', lid) or type(n) is not int or not 1 <= n <= 5:
        raise ValueError('리더 또는 모드 번호 오류')
    root = _root()
    if root is None:
        raise ValueError('WB Swap에서 모드 번들 폴더를 먼저 지정하세요.')
    folder = root / lid / str(n)
    if folder.resolve() != folder:
        raise ValueError('작업실 저장 위치 오류')
    return folder


def _revision(folder):
    return store.pointer(folder)


def current(lid, n):
    return store.ensure_present(_slot(lid,n)) if _root() else ''


def reserved_slots(lid):
    occupied=set()
    if _root():
        for n in range(1,6):
            try:
                if current(lid,n):
                    occupied.add(n)
            except store.ERRORS:
                occupied.add(n)
    return occupied


def versions(lid):
    result={}
    if _root():
        for n in range(1,6):
            try:
                if rev := current(lid,n):
                    result[n]=rev
            except store.ERRORS:
                continue
    return result


def _read(lid, n):
    path = _slot(lid, n)
    rev = store.ensure_present(path)
    if not rev:
        raise ValueError('빈 작업실 번호입니다.')
    return store.plain(path / rev,directory=True)


def _contents(folder, *, verify=False):
    """Cross-check the editor and application manifests as one flat revision."""
    lid,n=folder.parent.parent.name,int(folder.parent.name)
    store.plain(folder,directory=True)
    if not store.REVISION.fullmatch(folder.name):
        raise ValueError('저장본 번호 오류')
    items=store.json_file(folder/'items.json')
    rows,index,seal=store.editor_layout(folder,items,verify=verify)
    for item in items:
        path=store.check_item(folder,item,lid,n)
        if verify and store.digest_file(path)!=item['source_sha']:
            raise ValueError('저장한 파일이 변경되었습니다 · '+item['stable_name'])
        item['source']=str(path)
    return rows,index,items,seal


def slot_summary(lid):
    revisions,descriptions,errors={},{},{}
    if not _root():
        return revisions,descriptions,errors
    for n in range(1,6):
        try:
            folder=_slot(lid,n)
            rev=store.ensure_present(folder)
            if rev:
                revisions[n]=rev
                descriptions[n]=_contents(folder/rev)[0]
        except store.ERRORS as error:
            errors[n]=f'{n}번 모드 확인 필요 · {error}'
    return revisions,descriptions,errors


def describe(lid, n):
    return _contents(_read(lid,n))[0]


def assets(lid, n, i):
    return _assets(_read(lid, n), i)


def _assets(folder, i, contents=None):
    if contents is None:
        contents=_contents(folder)
    _,index,_,seal=contents
    if not 0 <= i < len(index):
        raise ValueError('저장된 파일 번호가 잘못되었습니다.')
    result = {}
    with store.plain(folder / 'state.bin').open('rb') as stream:
        for name, (offset, size) in index[i].items():
            stream.seek(offset)
            result[name] = stream.read(size)
            if len(result[name]) != size:
                raise ValueError('저장된 파일 길이가 일치하지 않습니다.')
            if seal and core.digest(result[name])!=seal['parts'][i][name]:
                raise ValueError('편집 데이터가 손상되었습니다 · '+name)
    return result


def _unpack(data):
    index = {}
    pos = 0
    while pos < len(data):
        if pos + 8 > len(data) or len(index) >= 300:
            raise ValueError('작업실 파일 목록 오류')
        length, size = struct.unpack_from('<II', data, pos)
        pos += 8
        if not 0 < length <= 240 or not size or pos + length + size > len(data):
            raise ValueError('작업실 파일 크기 오류')
        name = data[pos:pos + length].decode()
        pos += length
        if name in index:
            raise ValueError('중복 파일 이름')
        index[name] = (pos, size)
        pos += size
    if 'meta.json' not in index:
        raise ValueError('저장 정보가 필요합니다.')
    pos, length = index.pop('meta.json')
    meta = json.loads(data[pos:pos + length])
    if not isinstance(meta.get('rows'), list) or not 1 <= len(meta['rows']) <= 100:
        raise ValueError('저장할 파일을 먼저 불러오세요.')
    return meta, index


class PackedState:
    """Write the legacy binary format incrementally from immutable input buffers."""
    def __init__(self, files):
        self.files=dict(files)
        self.index={}
        self.parts=[]
        size=0
        if len(files)>300:
            raise ValueError('작업실 파일이 너무 많습니다.')
        for key,data in self.files.items():
            encoded=key.encode()
            if not 0<len(encoded)<=240 or not isinstance(data,bytes) or not data:
                raise ValueError('작업실 파일 크기 또는 형식 오류')
            header=struct.pack('<II',len(encoded),len(data))+encoded
            self.parts.extend((header,data))
            size+=len(header)
            if key!='meta.json':
                self.index[key]=(size,len(data))
            size+=len(data)
            if size>=store.MAX_STATE:
                raise ValueError('입력 용량 초과')
        self.meta=json.loads(self.files['meta.json'])
        self.size=size
        if not isinstance(self.meta.get('rows'),list) or not 1<=len(self.meta['rows'])<=100:
            raise ValueError('저장할 파일을 먼저 불러오세요.')


def _write_state(dest,data,parts,control=None):
    digest=hashlib.sha256()
    total=data.size if isinstance(data,PackedState) else len(data)
    with (dest/'state.bin').open('wb') as out:
        for b in data.parts if isinstance(data,PackedState) else (data,):
            raw=memoryview(b)
            for offset in range(0,len(raw),2**21):
                chunk=raw[offset:offset+2**21]
                out.write(chunk)
                digest.update(chunk)
                if control:
                    control.report(75+15*out.tell()/total,'편집 데이터 기록 중…')
        size=out.tell()
        out.flush()
        os.fsync(out.fileno())
    files={name:store.digest_file(dest/name) for name in ('index.json','items.json','rows.json')}
    files['state.bin']=digest.hexdigest()
    store.write_json(dest/'integrity.json',dict(version=1,size=size,parts=parts,files=files))


def source_snapshot(item, raw, files, n, revision):
    """Keep only portable content and metadata. Never persist user input paths."""
    fields=('stable_name','leader_id','old_hash','target_hash','kind','base','key',
            'source_sha','textures')
    return dict(item={k:item[k] for k in fields if k in item}, raw=raw, slot=n,
                revision=revision, parts={k:core.digest(v) for k,v in files.items()})


def _snapshot_source(snapshot,lid,supplied,row,files):
    source=str(supplied.get('origin','')).partition('+')[0]
    item=snapshot['item']
    raw=snapshot['raw']
    if (not re.fullmatch('[1-5]',source) or snapshot.get('slot')!=int(source)
            or snapshot.get('revision')!=supplied.get('sourceRevision','')
            or not isinstance(raw,bytes) or not raw or core.digest(raw)!=item['source_sha']
            or item.get('leader_id')!=lid or item.get('stable_name')!=row['resource']
            or (item.get('kind')=='dds')!=row['resource'].startswith('DDS/')):
        raise ValueError('편집 기준 파일과 저장할 리소스가 다릅니다 · '+row['name'])
    name=_required(row)[0]
    return item,raw,core.digest(files[name])==snapshot['parts'][name]


def _dds(row, image, dest):
    name = row['name']
    if not re.fullmatch(r'[0-9a-fA-F]{8}(?:_[0-9a-fA-F]{8})?\.dds', name, re.I):
        raise ValueError('잘못된 DDS 파일명')
    path = dest / name
    with path.open('wb') as out:
        image.transpose(card_mode.FLIP).save(out, 'DDS')
        out.flush()
        os.fsync(out.fileno())
    if card_mode.upright(path).size != image.size:
        raise ValueError('DDS 확인 실패')
    return dict(kind='dds', source=name, old_hash=path.stem, target_hash=path.stem,
                textures=[dict(name=name, width=image.width, height=image.height)])


def _check_size(pic, rig):
    if pic.format != 'PNG':
        raise ValueError('PNG 이미지를 사용하세요.')
    if rig:
        if max(pic.size) > 8192:
            raise ValueError('모션 텍스처는 가로·세로 각각 8192픽셀까지 지원합니다.')
    elif pic.width * pic.height > 32_000_000:
        raise ValueError('일반 이미지는 3,200만 픽셀까지 지원합니다.')


def _large_rig_blocks(image, tex, *, control=None):
    """Encode an already aligned atlas in strips, in Unity's storage row order."""
    import ispc_texcomp as codec
    fmt = card_mode.FORMATS[tex.m_TextureFormat]
    profile = codec.BC7EncSettings.from_profile('alpha_fast')
    chunks = []
    levels = max(1, tex.m_MipCount)
    total=sum(max(1,image.width>>i)*max(1,image.height>>i) for i in range(levels))
    done=0
    for level in range(levels):
        w, h = image.size
        padded_w = (w + 3) // 4 * 4
        for y in range(0, h, 128):
            if control:
                control.check()
            rows = min(128, h - y)
            # This is only the binary storage convention, as in card_mode.encode.
            strip = image.crop((0, h - y - rows, w, h - y)).transpose(card_mode.FLIP)
            padded_h = (rows + 3) // 4 * 4
            if w != padded_w or rows != padded_h:
                frame = Image.new('RGBA', (padded_w, padded_h))
                for x in range(0, padded_w, w):
                    frame.paste(strip, (x, 0))
                if rows < padded_h:
                    # Match card_mode.encode: repeat from row zero of the *flipped*
                    # page. Clamping at the top would change edge compression.
                    top = image.crop((0, h - min(4, h), w, h)).transpose(card_mode.FLIP)
                    for dy in range(rows, padded_h, top.height):
                        for x in range(0, padded_w, w):
                            frame.paste(top, (x, dy))
                strip = frame
            surface = codec.RGBASurface(strip.tobytes(), padded_w, padded_h)
            if fmt == 98:
                block = codec.compress_blocks_bc7(surface, profile)
            elif fmt == 71:
                block = codec.compress_blocks_bc1(surface)[:padded_w * padded_h // 2]
            else:
                block = codec.compress_blocks_bc3(surface)
            chunks.append(block)
            done+=w*rows
            if control:
                control.encoding(done/total)
        if level + 1 < levels:
            image = image.resize((max(1, w // 2), max(1, h // 2)), Image.Resampling.BOX)
    return b''.join(chunks)


def _resized_mips(old_size, new_size, count):
    """Preserve deliberately short chains. Only a full chain grows on upscale."""
    if count<=1:
        return 1
    old_max=max(old_size).bit_length()
    new_max=max(new_size).bit_length()
    return new_max if count>=old_max else min(count,new_max)


def _compressed_size(size, levels, fmt):
    w,h=size
    block=8 if fmt==71 else 16
    result=0
    for _ in range(levels):
        result+=((w+3)//4)*((h+3)//4)*block
        w,h=max(1,w//2),max(1,h//2)
    return result


def _encode(env, tex, image, dest, rig, *, control=None):
    w, h = tex.m_Width, tex.m_Height
    resize = rig and image.size != (w, h)
    if _same_pixels(tex, image):
        return None
    if tex.m_TextureFormat not in card_mode.FORMATS:
        raise ValueError('지원하지 않는 텍스처 형식입니다.')
    if rig and (resize or w * h > 32_000_000):
        if resize:
            tex.m_MipCount=_resized_mips((w,h),image.size,tex.m_MipCount)
        raw = _large_rig_blocks(image, tex, control=control)
        expected=_compressed_size(image.size,max(1,tex.m_MipCount),card_mode.FORMATS[tex.m_TextureFormat])
        if len(raw)!=expected:
            raise ValueError('모션 텍스처 밉맵 길이가 일치하지 않습니다.')
        if resize:
            tex.m_Width, tex.m_Height = image.size
            tex.m_CompleteImageSize = len(raw)
        elif len(raw) != len(tex.get_image_data()):
            raise ValueError('모션 텍스처 길이가 일치하지 않습니다.')
    else:
        tmp = dest / 'encode.png'
        if image.size != (w,h):
            # Legacy image-only imports use a game texture. Never stretch artwork
            # independently on the two axes. Native edits keep their source size.
            fitted=ImageOps.contain(image,(w,h),Image.Resampling.LANCZOS)
            image=Image.new('RGBA',(w,h))
            image.paste(fitted,((w-fitted.width)//2,(h-fitted.height)//2))
        image.save(tmp, 'PNG', compress_level=1)
        if control:
            control.check()
        raw = card_mode.encode(tmp, tex)
        tmp.unlink()
    if control:
        control.check()
    if tex.m_StreamData.size:
        if not resize:
            card_mode.replace_stream(env, tex, raw)
        else:
            from UnityPy.streams import EndianBinaryReader
            stream = tex.m_StreamData
            key = Path(stream.path).name
            old = env.file.files.get(key)
            if not old or stream.offset or old.bytes != tex.get_image_data():
                raise ValueError('독립 모션 텍스처가 아닙니다.')
            new = EndianBinaryReader(raw)
            new.flags = old.flags
            env.file.files[key] = new
            stream.size = len(raw)
            tex.save()
    else:
        tex.image_data = raw
        tex.save()
    return raw



def _check_atlas(name, files, page_size):
    """Validate the single Spine page and its rotated packed rectangles."""
    atlas = files[name + '.atlas'].decode('utf-8-sig').strip()
    lines = [line.strip() for line in atlas.splitlines()]
    if not lines or lines[0] != name + '.png':
        raise ValueError('모션 배치표의 첫 줄은 ' + name + '.png여야 합니다.')
    groups = [{}]
    for line in lines[1:]:
        if not line:
            raise ValueError('한 장짜리 모션 배치표만 지원합니다.')
        key, sep, value = line.partition(':')
        if not sep:
            groups.append({})
        elif key in ('size', 'xy', 'bounds', 'rotate'):
            if key in groups[-1]:
                raise ValueError('배치표의 항목이 중복되었습니다 · ' + key)
            groups[-1][key] = value.strip()
    def numbers(field, count):
        if not re.fullmatch(r'\d+(?:\s*,\s*\d+){' + str(count-1) + '}', field):
            raise ValueError('모션 영역의 좌표와 크기를 확인하세요.')
        return tuple(map(int, field.split(',')))
    if numbers(groups[0].get('size', ''), 2) != page_size:
        raise ValueError('모션 배치와 이미지 크기가 다릅니다.')
    if len(groups) == 1:
        raise ValueError('배치표에 모션 영역이 없습니다.')
    for region in groups[1:]:
        if 'bounds' in region:
            x, y, w, h = numbers(region['bounds'], 4)
        else:
            x, y = numbers(region.get('xy', ''), 2)
            w, h = numbers(region.get('size', ''), 2)
        rotate = region.get('rotate', 'false')
        if rotate in ('90', 'true', '270'):
            w, h = h, w
        elif rotate not in ('0', 'false', '180'):
            raise ValueError('지원하지 않는 아틀라스 영역 방향입니다.')
        if min(w, h) < 1 or x+w > page_size[0] or y+h > page_size[1]:
            raise ValueError('모션 영역이 이미지 범위를 벗어납니다.')


def _rig_source(lid, supplied, row, candidates, files):
    # A merged row keeps the underlying (leftmost) rig. A missing or stale
    # numbered source must never fall back to an unrelated game bundle.
    origin = str(supplied.get('origin', '')).split('+', 1)[0]
    if not origin.isdigit():
        return None
    n = int(origin)
    folder = _slot(lid, n)
    rev = _revision(folder)
    if supplied.get('sourceRevision', rev) != rev:
        raise ValueError('기준 모션 번호가 변경되었습니다. 다시 불러오세요.')
    if rev:
        folder = folder / rev
        rows = json.loads((folder/'items.json').read_text('utf8'))
    else:
        if 'variants' not in candidates:
            candidates['variants'] = mod_slots.variants(lid)
        variants = candidates['variants']
        rows = variants[n-1]['items'] if n <= len(variants) else []
    item = next((r for r in rows if r['stable_name'] == row['resource']), None)
    if not item or item.get('leader_id') != lid:
        raise ValueError('저장할 모션의 기준 번들이 없습니다. 모드 번호를 다시 선택하세요.')
    if rev:
        src = folder / item['source']
        if src.resolve().parent != folder or not re.fullmatch(r'\d+\.bundle', item['source']):
            raise ValueError('기준 모션 파일 경로 오류')
    else:
        import leader_override
        item = leader_override.effective(item)
        src = Path(item['source'])
    raw = src.read_bytes()
    if core.digest(raw) != item['source_sha']:
        raise ValueError('기준 모션 파일이 변경되었습니다. 다시 불러오세요.')
    # The saved PNG is lossless but Unity's texture is compressed. A motion-only
    # change must not compress the last saved texture for a second time.
    png_name = row['name']+'.png'
    same_png = bool(rev) and _assets(folder, rows.index(item))[png_name] == files[png_name]
    return item, raw, same_png


def _extras(textures, texts, name):
    return (
        {k: (t.m_Width, t.m_Height, t.m_TextureFormat, t.m_MipCount, core.digest(t.get_image_data()))
         for k,t in textures.items() if k != name},
        {k: core.digest(core.script_bytes(t)) for k,t in texts.items()
         if k not in (name+'.skel', name+'.atlas')}
    )


def _same_pixels(tex, image):
    if image.size != (tex.m_Width, tex.m_Height):
        return False
    # Avoid two additional full-page tobytes() copies on 8192 x 8192 rigs.
    other = tex.image
    for y in range(0, image.height, 128):
        box = (0, y, image.width, min(y+128, image.height))
        if other.crop(box).convert('RGBA').tobytes() != image.crop(box).tobytes():
            return False
    return True


def _check_motion_transfer(before, after, start):
    # The Spine reader supplies the index just after the animation count.
    # That count is part of the immutable prefix. Transfers retain destination
    # animation names, including the very first one.
    if (type(start) is not int or not 32 <= start < min(len(before), len(after))
            or before[:start] != after[:start] or not before[start-1]):
        raise ValueError('동작 이식 시 뼈대, 슬롯, 부착물과 동작 개수는 변경할 수 없습니다.')
    length = 0
    for i in range(5):
        pos = start+i
        if pos >= len(before):
            raise ValueError('첫 동작 이름의 길이를 확인할 수 없습니다.')
        value = before[pos]
        length |= (value & 127) << (7*i)
        if not value & 128:
            break
    else:
        raise ValueError('첫 동작 이름의 길이가 잘못되었습니다.')
    # Spine string lengths include one extra byte in their numeric value.
    end = pos + length
    if (length <= 1 or end >= min(len(before), len(after))
            or before[start:end] != after[start:end]
            or not before[pos+1:end].decode('utf-8').isprintable()):
        raise ValueError('이식할 동작의 시작 위치 또는 첫 동작 이름이 일치하지 않습니다.')


def _bundle(row, image, path, files, rawasset, catalog, native=None, *, supplied=None,
            strict_size=False, control=None):
    resource, name = row['resource'], row['name']
    entry = catalog.resolve(resource)
    if not entry or entry['name'] != resource:
        raise ValueError('저장 대상과 원본 목록이 다릅니다.')
    if native:
        item, source, same_png = native
        base, key, old_hash = bytes.fromhex(item['base']), item['key'], item['old_hash']
        env = core.load_bundle(source, base, key)
        if list(core.objects(env, 'AssetBundle')) != [resource+'.a']:
            raise ValueError('기준 모션 번들의 리소스가 다릅니다.')
    else:
        # Never repack with a key from another installation or patch.
        env, actual = rawasset(resource, with_entry=True)
        if actual != entry:
            raise ValueError('저장 대상과 원본 목록이 다릅니다.')
    textures = core.objects(env, 'Texture2D')
    rig = row['kind'] in ('class', 'vs')
    if rig and name not in textures:
        raise ValueError('연결된 파일에서 불러온 모션은 미리보기만 지원합니다. 이 모션 저장은 지원하지 않습니다.')
    if not native:
        base, key, old_hash = core.KNOWN_BASE, entry['key'], entry['hash']
    tex = textures.get(name) or next(iter(textures.values()))
    scripts = {}
    scripts_changed = False
    if rig:
        scripts = {name + ext: files[name + ext] for ext in ('.atlas', '.skel')}
        _check_atlas(name, files, image.size)
        texts = core.objects(env, 'TextAsset')
        if not scripts.keys() <= texts.keys():
            raise ValueError('연결된 파일을 사용하는 모션은 저장할 수 없습니다.')
        extras = _extras(textures, texts, name)
        for script, src in scripts.items():
            txt = texts[script]
            before = core.script_bytes(txt)
            if before != src:
                if native:
                    if not script.endswith('.skel') or not supplied or supplied.get('motionTransfer') is not True:
                        raise ValueError('기준 모션 파일의 배치표 또는 동작이 변경되었습니다. 다시 불러오세요.')
                    _check_motion_transfer(before, src, supplied.get('animationStart'))
                elif script.endswith('.skel'):
                    ver = lambda b: re.search(rb'[34]\.\d+\.', b[:50])
                    old, new = ver(before), ver(src)
                    if not new or (old and old.group() != new.group()):
                        raise ValueError('모션 Spine 버전이 일치하지 않습니다.')
                txt.m_Script = src.decode('utf-8', 'surrogateescape')
                txt.save()
                scripts_changed = True
    if (native or (strict_size and not rig)) and image.size != (tex.m_Width, tex.m_Height):
        raise ValueError('기준 이미지와 저장하는 텍스처의 크기가 다릅니다 · '+name)
    if control:
        control.check()
    raw = None
    if not (native and same_png):
        if control is None:
            raw = _encode(env, tex, image, path.parent, rig)
        else:
            raw = _encode(env, tex, image, path.parent, rig, control=control)
    if native and raw is None and not scripts_changed:
        content = source
    else:
        content = core.bundle.decrypt_bytes(env.file.save(packer='lz4'), base, key)
    if control:
        control.check()
    check = core.load_bundle(content, base, key)
    verified = core.objects(check, 'Texture2D')
    back = verified[tex.m_Name]
    if (back.m_Width, back.m_Height, back.m_MipCount) != (tex.m_Width, tex.m_Height,tex.m_MipCount):
        raise ValueError('저장한 텍스처 크기 확인 실패')
    if back.get_image_data() != (raw if raw is not None else tex.get_image_data()):
        raise ValueError('저장한 텍스처 확인 실패')
    check_text = core.objects(check, 'TextAsset')
    if any(core.script_bytes(check_text[k]) != v for k, v in scripts.items()):
        raise ValueError('저장한 모션 확인 실패')
    if rig and extras != _extras(verified, check_text, name):
        raise ValueError('모션 부가 텍스처 또는 스크립트가 달라져 저장을 중단했습니다.')
    store.write_bytes(path, content)
    return dict(source=path.name, base=base.hex(), key=key,
                old_hash=old_hash, target_hash=entry['hash'],
                textures=[dict(name=k, width=t.m_Width, height=t.m_Height) for k,t in textures.items()])


def _reuse_native(lid, origin, resource, files, dest, i, candidates):
    # Never re-encode an unchanged native bundle or DDS if we can prove its
    # original contents are identical to every submitted part.
    if not re.fullmatch('[1-5]', str(origin)):
        return None
    n = int(origin)
    folder = _slot(lid, n)
    rev = _revision(folder)
    if rev:
        folder = folder / rev
        saved = json.loads((folder / 'items.json').read_text('utf8'))
        index = next((j for j,x in enumerate(saved) if x['stable_name']==resource), None)
        if index is None or _assets(folder, index) != files:
            return None
        item = saved[index].copy()
        src = folder / item['source']
        if src.resolve().parent != folder or not src.is_file():
            return None
    elif ROOT is None:
        import leader_override
        if 'variants' not in candidates:
            candidates['variants'] = mod_slots.variants(lid)
        variants = candidates['variants']
        if n > len(variants):
            return None
        item = next((x for x in variants[n-1]['items'] if x['stable_name']==resource), None)
        if not item:
            return None

        def png(image):
            out = io.BytesIO()
            image.save(out, 'PNG', compress_level=2)
            return out.getvalue()

        if mod_slots.assets(item, png) != files:
            return None
        item = leader_override.effective(item).copy()
        src = Path(item['source'])
    else:
        return None
    raw = src.read_bytes()
    if core.digest(raw) != item['source_sha']:
        return None
    item.pop('package', None)
    item['source'] = src.name if item.get('kind') == 'dds' else f'{i}.bundle'
    store.write_bytes(dest / item['source'], raw)
    return item


def _prepare(lid, n, dest, data, meta, packed, originals, rawasset, catalog,
             *, snapshots=None, receipt=None, variants=None, control=None):
    known = {r['resource']:r for r in originals}
    items, rows, index, parts = [], [], [], []
    candidates = {} if variants is None else {'variants':variants}
    snapshots = snapshots or {}
    for i, supplied in enumerate(meta['rows']):
        resource = supplied['resource']
        if resource.startswith('DDS/'):
            row = dict(resource=resource, name=resource[4:], kind='image')
            if not store.DDS.fullmatch(row['name']):
                raise ValueError('잘못된 DDS 파일명')
        elif resource in known:
            row = known[resource]
        else:
            raise ValueError('현재 리더의 게임 리소스가 아닙니다 · ' + resource)
        if any(r['resource'] == resource for r in rows):
            raise ValueError('이미 저장하는 파일과 같은 이름입니다.')
        row = dict(row, custom=True)
        if control:
            control.resource(i,len(meta['rows']),row['name'])
        names = _required(row)
        files, offsets = {}, {}
        for name in names:
            key = str(i) + '/' + name
            if key not in packed:
                raise ValueError('저장에 필요한 파일 누락 · ' + name)
            start, length = offsets[name] = packed.pop(key)
            files[name] = data.files[key] if isinstance(data,PackedState) else data[start:start+length]
        with Image.open(io.BytesIO(files[names[0]])) as pic:
            _check_size(pic, row['kind'] in ('class', 'vs'))
        native = info = None
        snapshot=snapshots.get(i)
        if snapshot is not None:
            native=_snapshot_source(snapshot,lid,supplied,row,files)
        if row['kind'] in ('class', 'vs'):
            notes = supplied.get('partNotes')
            # [] marks a completed placement without any exceptional parts.
            if notes is not None:
                allowed = {'manual', 'clear', 'unmatched', 'fit', 'slot', 'alias'}
                if (not isinstance(notes, list) or len(notes) > 8192 or
                        any(not isinstance(pair, list) or len(pair) != 2 or
                            not isinstance(pair[0], str) or len(pair[0]) > 512 or
                            not isinstance(pair[1], str) or pair[1] not in allowed for pair in notes)):
                    raise ValueError('부품 배치 기록을 확인하세요.')
                row['partNotes'] = notes
            if native is None:
                native = _rig_source(lid, supplied, row, candidates, files)
        elif native is not None:
            # Reuse an untouched source byte-for-byte, including optional WB
            # overrides captured when the row was opened.
            if native[2]:
                info=dict(native[0])
                info['source']=row['name'] if resource.startswith('DDS/') else f'{i}.bundle'
                store.write_bytes(dest/info['source'],native[1])
        else:
            try:
                info = _reuse_native(lid, supplied.get('origin'), resource, files, dest, i, candidates)
            except (OSError, ValueError, KeyError, IndexError):
                info = None
        if not info:
            if control:
                control.check()
            with Image.open(io.BytesIO(files[names[0]])) as pic:
                image = pic.convert('RGBA')
            if resource.startswith('DDS/'):
                if native:
                    with Image.open(io.BytesIO(native[1]),formats=['DDS']) as before:
                        if before.size != image.size:
                            raise ValueError('기준 DDS와 이미지 크기가 다릅니다 · '+row['name'])
                info = _dds(row, image, dest)
            else:
                info = _bundle(row, image, dest / f'{i}.bundle', files, rawasset, catalog,
                               native, supplied=supplied, strict_size=isinstance(data,PackedState),
                               control=control)
            del image
        if control:
            control.check()
        raw=(dest / info['source']).read_bytes()
        info.update(source_sha=core.digest(raw),
                    studio_slot=n, stable_name=resource, status='분류 완료', error='',
                    leader_id=lid, leader=catalog.labels.get(lid, lid))
        index.append(offsets)
        rows.append(row)
        items.append(info)
        snapshot=source_snapshot(info,raw,files,n,dest.name)
        parts.append(snapshot['parts'])
        if receipt is not None:
            receipt.append(dict(row,files=files,n=n,i=i,origin=str(n),
                                sourceRevision=dest.name,sourceSnapshot=snapshot))
        del raw,snapshot
    if packed:
        raise ValueError('저장 대상 외 파일이 포함되어 있습니다.')
    for key, obj in [('index', index), ('items', items), ('rows', rows)]:
        store.write_json(dest / (key + '.json'), obj)
    _write_state(dest,data,parts,control)


@contextmanager
def _slot_lock(folder):
    import msvcrt
    with (folder / 'write.lock').open('a+b') as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise ValueError('다른 작업실에서 저장 중입니다.')
        yield


def _change(folder, action, variants, removed=(), *, recovery=False):
    """Only publish a notification after both the files and the slot pointer agree."""
    previous = folder / 'change.json'
    try:
        old = store.json_file(previous) if previous.exists() else {}
        if not isinstance(old,dict) or not isinstance(old.get('removed',[]),list):
            raise ValueError('기존 작업실 변경 정보가 올바르지 않습니다.')
    except store.ERRORS:
        if not recovery:
            raise
        old = {}
    change = dict(leader_id=folder.parent.name, slot=int(folder.name), action=action,
                  change=uuid.uuid4().hex, removed=sorted(set(old.get('removed', [])) | set(map(str, removed))))
    if variants is not None:
        change.update(order=[v['folder'] for v in variants], order_time=time.time_ns())
    return change


def _stage_change(folder, record):
    tmp = folder / (record['change'] + '.pending')
    try:
        store.write_json(tmp,record)
    except BaseException as error:
        _cleanup(tmp,error)
        raise
    return tmp


def _sources(lid, n, variants, folder):
    """Only ordinary, unshared imported files inside the configured MOD tree."""
    if n > len(variants) or not variants[n-1]['items']:
        return {}
    root = folder.parent.parent
    if root.name != 'leader-studio' or root.parent.name != '.wb-swap':
        raise ValueError('모드 번들 폴더를 확인하세요.')
    base = root.parent.parent
    protected = {'.wb-swap', 'shadowversewb_data', 'sk_res', 'dds_for_specialk'}
    other = {Path(row['source']) for i, v in enumerate(variants, 1) if i != n for row in v['items']}
    sources = {}
    for row in variants[n-1]['items']:
        path = Path(row['source'])
        if (row.get('leader_id') != lid or row.get('studio_slot') or not path.is_absolute()
                or path in other or path in sources or not path.is_relative_to(base)
                or protected.intersection(p.casefold() for p in path.parts) or path.resolve() != path
                or '..' in path.parts or not path.is_file() or path.is_symlink()):
            raise ValueError('선택한 모드의 파일 위치 또는 소유 정보를 확인하세요.')
        sources[path] = (row['source_sha'], row.get('kind') == 'dds')
    return sources


def delete_token(lid, n, variants, revision):
    folder = _slot(lid, n)
    sources = _sources(lid, n, variants, folder)
    if not (sources or revision):
        return ''
    return core.digest(json.dumps([str(folder), revision,
                                  sorted((str(p), *v) for p, v in sources.items())]).encode())


def _protect_file(source, copy):
    store.protect_file(source,copy)


def _cleanup(path, error=None):
    try:
        if path is not None:
            path.unlink(missing_ok=True)
    except OSError as cleanup:
        if error is not None:
            error.add_note(f'임시 파일 정리 실패 · {path} · {cleanup}')


def _recycle_mod(folder, paths, record):
    from studio_recycle import recycle
    base = folder.parents[3]
    guard = folder / ('rollback-' + uuid.uuid4().hex[:12])
    if guard.resolve() != guard or not guard.is_relative_to(base):
        raise ValueError('임시 복구 경로를 확인하세요.')
    guard.mkdir()
    keep = False
    copies = [(src, guard / str(i)) for i,src in enumerate(paths)]
    pending = None
    try:
        store.write_json(guard/'restore.json',
                         {copy.name:str(src.relative_to(base)) for src,copy in copies})
        for src, copy in copies:
            copy.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                # A studio revision is always flat. Never traverse user junctions.
                copy.mkdir()
                for f in src.iterdir():
                    if not f.is_file() or f.resolve() != f or f.is_symlink():
                        raise ValueError('저장본 안에 예상하지 못한 폴더 또는 링크가 있습니다.')
                    _protect_file(f, copy / f.name)
            else:
                _protect_file(src, copy)
        if record is not None:
            pending = _stage_change(folder, record)
        try:
            recycle(paths)
            if any(p.exists() for p in paths):
                raise OSError('휴지통 이동이 완료되지 않았습니다.')
            if pending is not None:
                os.replace(pending, folder / 'change.json')
        except Exception as exc:
            for src, copy in copies:
                try:
                    if not src.exists():
                        copy.rename(src)
                    elif copy.is_dir():
                        store.plain(src,directory=True)
                        # Some shell providers can leave an incomplete directory.
                        for backup in copy.iterdir():
                            original=src/backup.name
                            if not original.exists():
                                backup.rename(original)
                            elif store.digest_file(original)!=store.digest_file(backup):
                                keep=True
                    elif store.digest_file(src)!=store.digest_file(copy):
                        keep=True
                except (OSError,ValueError):
                    keep = True
            if keep:
                raise ValueError(f'휴지통 이동 중단 · 일부 파일의 복구 위치 · {guard}') from exc
            raise ValueError('휴지통 이동 또는 변경 기록에 실패해 모드를 그대로 유지했습니다.') from exc
    finally:
        _cleanup(pending)
        if not keep and guard.resolve() == guard:
            shutil.rmtree(guard, ignore_errors=True)


def delete_mod(lid, n, variants, expected, token):
    folder = _slot(lid, n)
    folder.mkdir(parents=True, exist_ok=True)
    with _slot_lock(folder):
        rev = _revision(folder)
        if not token or rev != expected or delete_token(lid, n, variants, rev) != token:
            raise ValueError('모드가 변경되었습니다. 작업실을 다시 열고 확인하세요.')
        sources = _sources(lid, n, variants, folder)
        for path, (digest, dds) in sources.items():
            data = path.read_bytes()
            if not data.startswith(b'DDS ' if dds else b'UnityFS\0') or core.digest(data) != digest:
                raise ValueError('모드 파일이 변경되었습니다. 다시 불러와 주세요.')
        pointer = folder / 'current.json'
        if pointer.resolve() != pointer:
            raise ValueError('저장 기록 경로를 확인하세요.')
        record = _change(folder, 'delete', variants, sources)
        paths = list(sources)
        if rev:
            saved = folder / rev
            if not saved.is_dir() or saved.resolve() != saved or saved.is_symlink():
                raise ValueError('작업실 저장본 경로를 확인하세요.')
            if (saved/'items.json').exists():
                _verified_files(saved)
            paths.extend([saved, pointer])
        _recycle_mod(folder, paths, record)
    if n <= len(variants):
        variants[n-1] = dict(folder=variants[n-1]['folder'], items=[])


class Committed(str):
    """String-compatible revision for older clients, with post-commit warnings."""
    def __new__(cls, revision, warning=''):
        obj=str.__new__(cls,revision)
        obj.warning=warning
        return obj


def _publish(folder, previous, variants, prepare, *, recovery=False, control=None):
    """Publish a prepared revision under the slot lock. The pointer is authoritative."""
    rev=uuid.uuid4().hex
    dest=folder/rev
    tmp=folder/(rev+'.tmp')
    ptr=folder/'current.json'
    if ptr.exists() and store.plain(ptr).stat().st_size>store.MAX_JSON:
        raise ValueError('현재 저장 기록이 너무 큽니다. 저장 위치를 확인하세요.')
    old=store.plain(ptr).read_bytes() if ptr.exists() else None
    pending=None
    dest.mkdir()
    try:
        prepare(dest)
        if control:
            control.report(95,'저장 파일 검증 중…')
        # Validate all names and file boundaries before making them visible.
        _contents(dest)
        store.write_json(tmp,dict(revision=rev,previous=previous))
        record=_change(folder,'save',variants,recovery=recovery)
        record['revision']=rev
        pending=_stage_change(folder,record)
        if control:
            control.report(99,'저장 기록 확정 준비 중…')
        # Even a non-cooperating writer must not be silently overwritten during
        # a lengthy image encode. Cooperating windows also hold write.lock.
        if (store.plain(ptr).read_bytes() if ptr.exists() else None)!=old:
            raise ValueError('저장하는 동안 대상 모드가 변경되었습니다. 다른 번호에 저장하세요.')
        if control:
            control.fence()
        os.replace(tmp,ptr)
        try:
            os.replace(pending,folder/'change.json')
        except Exception as notify:
            try:
                if _revision(folder)!=rev:
                    raise ValueError('저장 직후 대상 모드가 다시 변경되었습니다.')
                if old is None:
                    ptr.unlink()
                else:
                    store.write_bytes(tmp,old)
                    os.replace(tmp,ptr)
            except Exception as rollback:
                notify.add_note(f'이전 저장 기록 복원 실패 · {rollback}')
                try:
                    active=_revision(folder)
                except store.ERRORS as inspect:
                    notify.add_note(f'저장 상태 확인 실패 · {inspect}')
                else:
                    if active==rev:
                        # Do not report a failure or discard a revision that became
                        # active. WB also polls the pointer independent of change.json.
                        _cleanup(tmp)
                        _cleanup(pending)
                        return Committed(rev,f'저장 완료 · 변경 알림 실패 · {notify}')
            raise
    except BaseException as error:
        _cleanup(tmp,error)
        _cleanup(pending,error)
        try:
            if _revision(folder)!=rev and dest.resolve()==dest:
                shutil.rmtree(dest)
        except Exception as cleanup:
            # Preserve an uncertain revision and the original diagnostic.
            error.add_note(f'임시 저장본 정리 실패 · {dest} · {cleanup}')
        raise
    return Committed(rev)


def save(lid, n, data, originals, rawasset, catalog, *, variants=None,
         snapshots=None, receipt=None, check_target=None, cancel=None, progress=None,
         begin_commit=None):
    """Stage a complete immutable revision, keeping the previous one intact."""
    control=_SaveControl(cancel,progress,begin_commit)
    control.report(6,'저장 위치 확인 중…')
    folder=_slot(lid,n)
    if isinstance(data,PackedState):
        meta,packed=data.meta,data.index.copy()
    else:
        meta,packed=_unpack(data)
    folder.mkdir(exist_ok=True,parents=True)
    with _slot_lock(folder):
        prev=store.ensure_present(folder)
        if (meta.get('revision') or '')!=prev:
            raise ValueError('다른 창에서 변경한 번호입니다. 다른 번호에 저장하거나 최신 모드를 확인하세요.')
        control.report(8,'대상 모드 확인 중…')
        if prev:
            _contents(folder/prev,verify=True)

        def build(dest):
            _prepare(lid,n,dest,data,meta,packed,originals,rawasset,catalog,
                     snapshots=snapshots,receipt=receipt,variants=variants,control=control)
            control.report(92,'저장할 기준 파일 확인 중…')
            if check_target:
                check_target()

        return _publish(folder,prev,variants,build,control=control)


def pointer_token(lid,n):
    folder=_slot(lid,n)
    path=folder/'current.json'
    if path.exists() or path.is_symlink():
        return store.digest_file(path)
    return ''


def _history(folder):
    """List candidates cheaply. Restoration and cleanup re-verify all payloads."""
    if not folder.exists():
        return []
    revision=previous=''
    try:
        revision=_revision(folder)
        if revision:
            previous=store.json_file(folder/'current.json').get('previous','')
    except store.ERRORS:
        pass
    result=[]
    for path in folder.iterdir():
        if not store.REVISION.fullmatch(path.name) or path.is_symlink() or path.resolve()!=path:
            continue
        try:
            rows,_,_,_= _contents(path)
            members=list(path.iterdir())
            size=sum(store.plain(member).stat().st_size for member in members)
            created=path.stat().st_mtime
        except store.ERRORS:
            continue
        result.append(dict(revision=path.name,created=created,count=len(rows),size=size,
                           current=path.name==revision,previous=path.name==previous))
    return sorted(result,key=lambda row:(row['created'],row['revision']),reverse=True)


def history(lid,n):
    return _history(_slot(lid,n))


def _verified_files(folder):
    contents=_contents(folder,verify=True)
    rows,_,items,seal=contents
    files={'state.bin','rows.json','items.json','index.json'}
    files.update(Path(item['source']).name for item in items)
    if seal:
        files.add('integrity.json')
    if files!={path.name for path in folder.iterdir()}:
        raise ValueError('저장본에 작업실에서 관리하지 않는 파일이 있습니다.')
    for i,row in enumerate(rows):
        parts=_assets(folder,i,contents)
        with Image.open(io.BytesIO(parts[_required(row)[0]])) as image:
            _check_size(image,row['kind'] in ('class','vs'))
            image.verify()
    return contents,files


def restore(lid,n,revision,expected_token,*,variants=None,receipt=None):
    """Copy a verified candidate to a fresh revision. Never mutate the original."""
    folder=_slot(lid,n)
    if not isinstance(revision,str) or not store.REVISION.fullmatch(revision):
        raise ValueError('복원할 저장본 번호를 확인하세요.')
    with _slot_lock(folder):
        if pointer_token(lid,n)!=expected_token:
            raise ValueError('저장 기록이 변경되었습니다. 복원 목록을 새로 확인하세요.')
        try:
            previous=_revision(folder)
        except store.ERRORS:
            previous=''
        if revision==previous:
            raise ValueError('이미 사용 중인 저장본입니다.')
        source=folder/revision
        _,members=_verified_files(source)

        def build(dest):
            for name in members:
                with store.plain(source/name).open('rb') as src,(dest/name).open('xb') as dst:
                    shutil.copyfileobj(src,dst,length=1024*1024)
                    dst.flush()
                    os.fsync(dst.fileno())
            contents,_=_verified_files(dest)
            rows,_,items,_=contents
            if receipt is not None:
                for i,(row,item) in enumerate(zip(rows,items)):
                    files=_assets(dest,i,contents)
                    raw=Path(item['source']).read_bytes()
                    receipt.append(dict(row,files=files,n=n,i=i,origin=str(n),
                                        sourceRevision=dest.name,
                                        sourceSnapshot=source_snapshot(item,raw,files,n,dest.name)))

        return _publish(folder,previous,variants,build,recovery=True)


def prune(lid,n,expected_token,*,keep=3,max_bytes=1024**3):
    """Explicit, recycle-only retention. Current and previous are always protected."""
    if type(keep) is not int or keep<2 or type(max_bytes) is not int or max_bytes<1:
        raise ValueError('보관 수와 보관 용량을 확인하세요.')
    folder=_slot(lid,n)
    if not folder.is_dir():
        return 0
    with _slot_lock(folder):
        if pointer_token(lid,n)!=expected_token:
            raise ValueError('저장 기록이 변경되었습니다. 보관 목록을 새로 확인하세요.')
        current=store.ensure_present(folder)
        rows=_history(folder)
        if current and not any(row['current'] for row in rows):
            raise ValueError('현재 저장본을 검증한 뒤 이전 기록을 정리하세요.')
        if current:
            _verified_files(folder/current)
        elif not (folder/'change.json').is_file():
            raise ValueError('현재 저장 기록이 없어 복구 후보를 그대로 유지합니다.')
        protected={r['revision'] for r in rows if r['current'] or r['previous']}
        if len(protected)<2:
            protected.update(r['revision'] for r in rows[:2])
        used=sum(r['size'] for r in rows if r['revision'] in protected)
        recycle=[]
        for row in rows:
            if row['revision'] in protected:
                continue
            if len(protected)<keep and used+row['size']<=max_bytes:
                protected.add(row['revision'])
                used+=row['size']
                continue
            candidate=folder/row['revision']
            _verified_files(candidate)
            recycle.append(candidate)
        if recycle:
            _recycle_mod(folder,recycle,None)
        return len(recycle)
