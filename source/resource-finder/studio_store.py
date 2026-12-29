"""Shared on-disk invariants for the WB library and the native editor."""

import hashlib
import json
import os
import re
import shutil
import uuid
from pathlib import Path


REVISION = re.compile(r"[0-9a-f]{32}")
DDS = re.compile(r"[0-9a-f]{8}(?:_[0-9a-f]{8})?\.dds", re.I)
MAX_STATE = 350_000_000
MAX_JSON = 16 * 1024**2
ERRORS = (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError, RecursionError)


def write_bytes(path, data):
    """Write the complete payload and flush the file before publishing any reference."""
    with Path(path).open("wb") as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())


def write_json(path, value, *, indent=None):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=indent).encode("utf8")
    write_bytes(path, raw)


def protect_file(source, destination):
    """Use a second NTFS link or a flushed copy before publishing a rollback journal."""
    try:
        os.link(source, destination)
    except OSError:
        with Path(source).open("rb") as src, Path(destination).open("xb") as dest:
            shutil.copyfileobj(src, dest, length=1024 * 1024)
            dest.flush()
            os.fsync(dest.fileno())
        shutil.copystat(source, destination)


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        write_json(temp, value, indent=2)
        os.replace(temp, path)
    except BaseException as error:
        try:
            temp.unlink(missing_ok=True)
        except OSError as cleanup:
            error.add_note(f"임시 파일 정리 실패 · {temp} · {cleanup}")
        raise


def plain(path, *, directory=False):
    """Never follow links, junctions or a redirected ancestor in the private tree."""
    if path.resolve() != path or path.is_symlink() or not (
        path.is_dir() if directory else path.is_file()
    ):
        raise ValueError("작업실 저장 경로를 확인하세요 · " + path.name)
    return path


def json_file(path):
    plain(path)
    if path.stat().st_size > MAX_JSON:
        raise ValueError("작업실 저장 정보의 크기를 확인하세요 · " + path.name)
    return json.loads(path.read_bytes())


def digest_file(path):
    with plain(path).open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def pointer(folder):
    path = folder / "current.json"
    if not path.exists() and not path.is_symlink():
        return ""
    revision = json_file(path)["revision"]
    if not isinstance(revision, str) or not REVISION.fullmatch(revision):
        raise ValueError("저장 기록 번호가 잘못되었습니다.")
    return revision


def ensure_present(folder):
    """A save marker without a pointer is damaged, never an empty imported slot."""
    revision = pointer(folder)
    marker = folder / "change.json"
    if not revision and marker.exists():
        change = json_file(marker)
        if (not isinstance(change, dict) or change.get("action") != "delete"
                or change.get("leader_id") != folder.parent.name or change.get("slot") != int(folder.name)):
            raise ValueError("작업실 저장 기록이 있지만 현재 저장본을 찾을 수 없습니다.")
    return revision


def check_item(folder, item, lid, n):
    if (not isinstance(item, dict) or item.get("leader_id") != lid
            or type(item.get("studio_slot")) is not int or item["studio_slot"] != n
            or item.get("status") != "분류 완료"):
        raise ValueError("리더 또는 모드 번호 불일치")
    name, filename = item["stable_name"], item["source"]
    if not isinstance(name, str) or not isinstance(filename, str):
        raise ValueError("리소스 이름 오류")
    if item.get("kind") == "dds":
        if not DDS.fullmatch(filename) or name.casefold() != "dds/" + filename.casefold():
            raise ValueError("DDS 이름 불일치")
    elif (not re.fullmatch(r"[0-9]+\.bundle", filename)
          or not re.search(r"(?<!\d)" + re.escape(lid) + r"(?!\d)", name)):
        raise ValueError("저장한 번들 이름 또는 리더 번호 오류")
    path = plain(folder / filename)
    if (not isinstance(item["source_sha"], str)
            or not re.fullmatch("[0-9a-f]{64}", item["source_sha"])):
        raise ValueError("저장한 파일의 검증 정보 오류")
    return path


def check_seal(folder, *, payload=False):
    """Older revisions have no seal. Validate those by structure and bundle digests."""
    seal = folder / "integrity.json"
    if not seal.exists():
        return None
    manifest = json_file(seal)
    if not isinstance(manifest, dict) or manifest.get("version") != 1:
        raise ValueError("저장본 검증 정보 형식 오류")
    files = manifest["files"]
    for name in ("index.json", "rows.json", "items.json", "state.bin"):
        if name != "state.bin" or payload:
            if digest_file(folder / name) != files[name]:
                raise ValueError("저장본이 변경되었습니다 · " + name)
    return manifest


def required_files(row):
    if row["kind"] in ("class", "vs"):
        return [row["name"] + ext for ext in (".png", ".atlas", ".skel")]
    return ["input.png"]


def editor_layout(folder, items, *, verify=False):
    """Validate indices without reading large payloads into memory."""
    rows = json_file(folder / "rows.json")
    index = json_file(folder / "index.json")
    if (not isinstance(rows, list) or not 1 <= len(rows) <= 100
            or not isinstance(index, list) or not isinstance(items, list)
            or len(rows) != len(index) or len(rows) != len(items)):
        raise ValueError("저장한 작업실 파일 목록이 일치하지 않습니다.")
    size = plain(folder / "state.bin").stat().st_size
    if not 0 < size < MAX_STATE:
        raise ValueError("저장한 편집 데이터 크기 오류")
    seal = check_seal(folder, payload=verify)
    if seal and (seal.get("size") != size or len(seal["parts"]) != len(rows)):
        raise ValueError("저장한 편집 데이터 길이 오류")
    resources = set()
    spans = []
    for i, (row, offsets, item) in enumerate(zip(rows, index, items)):
        name = item["stable_name"]
        if (not isinstance(row, dict) or not isinstance(name,str) or row.get("resource") != name
                or name in resources or row.get("name") != name.split("/")[-1]
                or row.get("kind") not in ("class", "vs", "still", "portrait", "image")
                or not isinstance(offsets, dict) or set(offsets) != set(required_files(row))
                or (seal and set(seal["parts"][i]) != set(offsets))):
            raise ValueError("작업실 리소스와 번들 목록이 다릅니다.")
        resources.add(name)
        for start, length in offsets.values():
            if (type(start) is not int or type(length) is not int or start < 0 or length < 1
                    or start + length > size):
                raise ValueError("저장한 파일 위치 또는 크기 오류")
            spans.append((start, start+length))
    spans.sort()
    if any(end > start for (_, end), (start, _) in zip(spans, spans[1:])):
        raise ValueError("저장본의 파일 위치가 겹칩니다.")
    return rows, index, seal


def guard_active(item):
    """A valid old file must not be applied after its slot has advanced."""
    n = item.get("studio_slot")
    if not n:
        return
    if item.get("studio_error"):
        raise ValueError(item["studio_error"])
    source = Path(item["source"])
    slot = source.parent.parent
    if (not source.is_absolute() or slot.name != str(n) or slot.parent.name != item["leader_id"]
            or slot.parent.parent.name != "leader-studio"
            or slot.parent.parent.parent.name != ".wb-swap"
            or not REVISION.fullmatch(source.parent.name)
            or pointer(slot) != source.parent.name):
        raise ValueError("작업실 모드가 변경되었습니다. 다시 확인하고 적용하세요.")
    plain(source)


def guard_selection(modroot, lid, number, items):
    """Do not let a cached import stand in for a newer, or damaged, studio slot."""
    selected = [item for item in items if item.get("studio_slot")]
    for item in selected:
        guard_active(item)
    if not modroot:
        return
    if not re.fullmatch(r"1[0-9]{3}", str(lid)) or type(number) is not int or not 1 <= number <= 5:
        if selected:
            raise ValueError("적용할 작업실 번호를 확인하세요.")
        return
    folder = Path(modroot).resolve() / ".wb-swap" / "leader-studio" / str(lid) / str(number)
    if not selected and not (folder/"current.json").exists() and not (folder/"change.json").exists():
        return
    revision = ensure_present(folder)
    if (bool(revision) != bool(selected) or
            any(Path(item["source"]).parent != folder / revision for item in selected)):
        raise ValueError("선택한 모드가 변경되었습니다. 목록을 다시 확인하고 적용하세요.")
