"""Create a verified, non-overwriting backup ZIP without buffering mod files."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import unicodedata
import zipfile


_MIB = 1024 * 1024
_CHUNK = _MIB
_MANIFEST = "manifest.json"
_INVALID = re.compile(r'[<>:"\\|?*\x00-\x1f]')
_DEVICE = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[1-9¹²³]) *(?:\.|$)", re.I)


def _validate_names(names):
    # Avoid ambiguous or unextractable paths on case-insensitive Windows volumes.
    seen = {_MANIFEST}
    for name in names:
        if (not isinstance(name, str) or _INVALID.search(name) or len(name.encode()) > 65535
                or any(not part or part.endswith((" ", ".")) or _DEVICE.match(part)
                       for part in name.split("/"))):
            raise ValueError(f"잘못된 백업 경로입니다. {name!r}")
        key = unicodedata.normalize("NFC", name).casefold()
        if key in seen:
            raise ValueError(f"중복된 백업 경로입니다. {name}")
        seen.add(key)
    for key in seen:
        while "/" in key:
            key = key.rsplit("/", 1)[0]
            if key in seen:
                raise ValueError(f"백업 파일과 폴더의 이름이 같습니다. {key}")


def _stamp(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"일반 파일만 백업할 수 있습니다. {path}")
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_dev, info.st_ino


def _meter(progress, stage, total):
    done = reported = 0
    if progress is not None:
        progress(stage, 0, total)

    def advance(count):
        nonlocal done, reported
        done += count
        if progress is not None and (done == total or done - reported >= _CHUNK):
            progress(stage, done, total)
            reported = done

    return advance


def _digest(reader, name, size, advance, writer=None):
    digest = hashlib.sha256()
    remaining = size
    while block := reader.read(_CHUNK):
        remaining -= len(block)
        if remaining < 0:
            break
        if writer is not None:
            writer.write(block)
        digest.update(block)
        advance(len(block))
    if remaining:
        raise OSError(f"백업 파일 크기가 달라졌습니다. {name}")
    return digest.hexdigest()


def _json(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")


def write_archive(destination: Path, files: dict[str, Path], metadata: dict, progress=None) -> Path:
    """Publish only after both the contents and the original file stamps check out."""
    destination = Path(destination)
    if destination.suffix.lower() != ".zip" or _INVALID.search(destination.name) or _DEVICE.match(destination.name):
        raise ValueError("백업 파일 이름과 .zip 확장자를 확인하세요.")
    if os.path.lexists(destination):
        raise FileExistsError(f"같은 이름의 파일이 이미 있습니다. {destination}")
    if "files" in metadata:
        raise ValueError("백업 정보의 files 항목은 자동으로 생성됩니다.")
    _validate_names(files)
    sources = []
    for name, path in files.items():
        path = Path(path)
        sources.append((name, path, _stamp(path)))
    total = sum(stamp[0] for _, _, stamp in sources)
    # ZIP_STORED needs two names per entry plus one in JSON. Allow for ZIP64
    # headers, formatted checksums and some free space on the destination drive.
    overhead = sum(3 * len(name.encode()) + 512 for name in files)
    required = total + overhead + len(_json(metadata)) + 16 * _MIB
    destination.parent.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(destination.parent).free
    if free < required:
        raise OSError(f"백업 공간이 부족합니다. 필요 {(required + _MIB - 1) // _MIB:,} MiB, "
                      f"사용 가능 {free // _MIB:,} MiB")

    records = []
    temp = tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".wb-", suffix=".tmp", delete=False)
    partial = Path(temp.name)
    try:
        with temp:
            advance = _meter(progress, "백업 파일 작성 중", total)
            with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
                for name, path, stamp in sources:
                    info = zipfile.ZipInfo.from_file(path, name, strict_timestamps=False)
                    with path.open("rb") as src, archive.open(info, "w") as dst:
                        sha = _digest(src, name, stamp[0], advance, dst)
                    records.append({"path": name, "size": stamp[0], "sha256": sha})
                manifest = _json({**metadata, "files": records})
                archive.writestr(_MANIFEST, manifest)
            temp.flush()
            os.fsync(temp.fileno())

        written = _stamp(partial)
        advance = _meter(progress, "백업 파일 검증 중", total)
        with zipfile.ZipFile(partial) as archive:
            if archive.namelist() != [r["path"] for r in records] + [_MANIFEST] or archive.read(_MANIFEST) != manifest:
                raise OSError("백업 파일 목록 검증에 실패했습니다.")
            for record in records:
                name = record["path"]
                with archive.open(name) as src:
                    if _digest(src, name, record["size"], advance) != record["sha256"]:
                        raise OSError(f"백업 내용 검증에 실패했습니다. {name}")
        for name, path, stamp in sources:
            if _stamp(path) != stamp:
                raise OSError(f"백업 중 원본이 변경되었습니다. {name}")
        if _stamp(partial) != written:
            raise OSError("검증 중 백업 파일이 변경되었습니다.")

        # A competing writer can claim the destination after the initial check.
        # Windows rename and POSIX link both fail atomically if that happened.
        if os.name == "nt":
            partial.rename(destination)
            partial = None
        else:
            os.link(partial, destination)
        return destination
    finally:
        if partial is not None:
            partial.unlink(missing_ok=True)
