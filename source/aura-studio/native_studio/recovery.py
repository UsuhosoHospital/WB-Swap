"""Per-window crash drafts. Only an inactive window's committed draft can be opened."""

import hashlib
import json
import math
import os
import re
import sys
import tempfile
import threading
import time
import uuid
import weakref
from contextlib import contextmanager
from dataclasses import dataclass, fields, replace
from functools import lru_cache
from pathlib import Path

from .document import ATLAS_BITS, SCENES, State, _freeze, by_kind

_ID = re.compile(r"[0-9a-f]{32}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_OWN_DATA = re.compile(r"([0-9a-f]{64})\.blob|[0-9a-f]{32}\.tmp")
_SCHEMA = 1
_MAX_META = 8 * 1024**2
_MAX_BYTES = 2 * 1024**3
_BROKEN = "자동 복구 데이터가 손상되었거나 형식이 올바르지 않습니다."


@lru_cache(maxsize=1)
def _test_folder():
    return tempfile.TemporaryDirectory(prefix="studio-recovery-test-")


def _root():
    if "--test" in sys.argv:
        return Path(_test_folder().name)
    if override := os.environ.get("WB_STUDIO_RECOVERY_DIR"):
        return Path(override)
    return (
        Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
        / "WB Swap/recovery"
    )


def _plain(path):
    return path.is_file() and not path.is_symlink() and path.resolve() == path


def _stamp(path):
    info = path.stat()
    return info.st_ino, info.st_size, info.st_mtime_ns


def _acquire(folder, create=False):
    lock = folder / "active.lock"
    if not create and not _plain(lock):
        raise ValueError(_BROKEN)
    handle = lock.open("x+b" if create else "r+b")
    try:
        if create:
            handle.write(b"1")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        handle.close()
        raise
    # The OS releases the lock even when the process terminates abruptly.
    return handle


def _write(path, data):
    tmp = path.with_name(uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _prune(folder, keep=()):
    # Never walk subdirectories or remove files with user-chosen names.
    for path in folder.iterdir():
        match = _OWN_DATA.fullmatch(path.name)
        if match and match[1] not in keep and _plain(path):
            path.unlink(missing_ok=True)


def _remove_empty(folder):
    lock = folder / "active.lock"
    if _plain(lock):
        lock.unlink(missing_ok=True)
    if not any(folder.iterdir()):
        folder.rmdir()


def _valid_view(scene, tab):
    return scene in SCENES and type(tab) is int and 0 <= tab <= 3


def _json_pairs(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError(_BROKEN)
    return result


@dataclass(frozen=True)
class Draft:
    id: str
    updated: float
    slot: int
    scene: str
    tab: int
    change: str
    implicit: tuple = ()


def _read_manifest(folder, leader):
    path = folder / "draft.json"
    if not _plain(path) or path.stat().st_size > _MAX_META:
        raise ValueError(_BROKEN)
    data = json.loads(path.read_bytes(), object_pairs_hook=_json_pairs)
    try:
        # A 0.8.31 draft predates atlas provenance. State can infer its
        # initial value from the stored slot and rows when the field is absent.
        if isinstance(data, dict) and isinstance(data.get("state"), dict):
            data["state"].setdefault("missing_atlases", None)
            # Earlier drafts did not borrow a rig as part of image placement.
            data["state"].setdefault("prior_rigs", {})
        meta = Draft(
            folder.name,
            data["updated"],
            data["slot"],
            data["scene"],
            data["tab"],
            data["change"],
            tuple(data["implicit"]),
        )
        if (
            type(data["schema"]) is not int
            or data["schema"] != _SCHEMA
            or data["session"] != folder.name
            or data["leader"] != leader
            or not _ID.fullmatch(meta.change)
            or not isinstance(data["implicit"], list)
            or len(meta.implicit) > len(ATLAS_BITS)
            or not all(isinstance(key, str) for key in meta.implicit)
            or type(meta.slot) is not int
            or not 0 <= meta.slot <= 5
            or not _valid_view(meta.scene, meta.tab)
            or type(meta.updated) not in (int, float)
            or not math.isfinite(meta.updated)
            or not 0 < meta.updated < 253402214400
            or not isinstance(data["state"], dict)
            or set(data["state"]) != {f.name for f in fields(State)}
        ):
            raise ValueError(_BROKEN)
    except (TypeError, KeyError, OverflowError) as exc:
        raise ValueError(_BROKEN) from exc
    return meta, data["state"]


def _restore(folder, payload):
    # A draft contains typed JSON data and content IDs, never file paths to
    # follow or pickled Python objects. Reuse identical blobs by identity.
    loaded = {}
    size = 0

    def decode(value, depth=0):
        nonlocal size
        if depth > 24:
            raise ValueError(_BROKEN)
        if isinstance(value, list):
            return [decode(v, depth + 1) for v in value]
        if not isinstance(value, dict):
            if type(value) is float and not math.isfinite(value):
                raise ValueError(_BROKEN)
            return value
        if "$blob" not in value:
            return {k: decode(v, depth + 1) for k, v in value.items()}
        digest, length = value["$blob"], value.get("size")
        if (
            set(value) != {"$blob", "size"}
            or not isinstance(digest, str)
            or not _DIGEST.fullmatch(digest)
            or type(length) is not int
            or length < 0
        ):
            raise ValueError(_BROKEN)
        if digest not in loaded:
            size += length
            path = folder / (digest + ".blob")
            if size > _MAX_BYTES or not _plain(path) or path.stat().st_size != length:
                raise ValueError(_BROKEN)
            with path.open("rb") as stream:
                raw = stream.read(length + 1)
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError(_BROKEN)
            loaded[digest] = raw
        if len(loaded[digest]) != length:
            raise ValueError(_BROKEN)
        return loaded[digest]

    try:
        try:
            state = decode(payload)
        finally:
            # Break recursive closure cycles now, not at a later GC pass.
            decode = None
        if any(
            type(state[k]) is not bool
            for k in ("dirty", "rows_dirty", "picture_pending")
        ):
            raise ValueError(_BROKEN)
        if any(
            not isinstance(state[k], dict)
            for k in ("rows", "other_places", "manual_scopes", "results", "references")
        ):
            raise ValueError(_BROKEN)
        doc = State(**state)
        if (
            not doc.unsaved
            or not isinstance(doc.caption, str)
            or (doc.image is not None and not isinstance(doc.image, bytes))
        ):
            raise ValueError(_BROKEN)
        if any(
            type(b) is not int or not 1 <= b <= 3 for b in doc.manual_scopes.values()
        ):
            raise ValueError(_BROKEN)
        for image in (*doc.results.values(), *doc.references.values()):
            if not isinstance(image, bytes) or not image:
                raise ValueError(_BROKEN)
        previous = [
            (row["resource"], row) for row in doc.prior_rigs.values() if row is not None
        ]
        for resource, row in (*doc.rows.items(), *previous):
            if (
                not isinstance(row, dict)
                or row["resource"] != resource
                or not isinstance(row["name"], str)
                or row["kind"] not in ("class", "vs", "image", "portrait", "still")
                or not isinstance(row["files"], dict)
                or not row["files"]
                or any(
                    not isinstance(buf, bytes) or not buf
                    for buf in row["files"].values()
                )
            ):
                raise ValueError(_BROKEN)
        for k, bits in ATLAS_BITS.items():
            if doc.saved_mask & bits and not by_kind(doc.rows.values(), k):
                raise ValueError(_BROKEN)
        return doc
    except (KeyError, TypeError, OverflowError, AttributeError) as exc:
        raise ValueError(_BROKEN) from exc


class RecoverySession:
    """One writer with latest-only scheduling and a separate directory per window."""

    def __init__(self, leader_id, root=None, *, original=()):
        self.leader = str(leader_id)
        if not re.fullmatch(r"[0-9]{1,16}", self.leader):
            raise ValueError("자동 복구 리더 번호를 확인하세요.")
        self.root = (
            Path(root) if root is not None else _root()
        ).resolve() / self.leader
        if self.root.resolve() != self.root:
            raise ValueError("자동 복구 폴더를 확인하세요.")
        self.folder = self.root / uuid.uuid4().hex
        self.folder.mkdir(parents=True)
        self._lease = _acquire(self.folder, create=True)
        self._original = tuple(
            _freeze(row) for row in original if row["kind"] in ATLAS_BITS
        )
        self._previous = {}
        self._previous_owner = None
        self._stamps = {}
        self._condition = threading.Condition()
        self._pending = None
        self._worker = None
        self._error = ""
        self._closed = False

    def candidates(self):
        found = []
        for folder in self.root.iterdir():
            if (
                folder == self.folder
                or not _ID.fullmatch(folder.name)
                or folder.resolve() != folder
                or not (folder / "draft.json").is_file()
            ):
                continue
            try:
                with _acquire(folder):
                    found.append(_read_manifest(folder, self.leader)[0])
            except OSError:
                # Another window is using this draft or it just closed.
                continue
            except (ValueError, RecursionError):
                self._report(_BROKEN)
        return sorted(found, key=lambda d: d.updated, reverse=True)

    @contextmanager
    def _open(self, draft):
        if not isinstance(draft, Draft) or not _ID.fullmatch(draft.id):
            raise ValueError(_BROKEN)
        folder = self.root / draft.id
        if folder == self.folder or folder.resolve() != folder:
            raise ValueError(_BROKEN)
        with _acquire(folder):
            current, payload = _read_manifest(folder, self.leader)
            if current != draft:
                raise ValueError("복구 대상이 변경되었습니다. 다시 확인하세요.")
            yield folder, payload

    def load(self, draft):
        with self._open(draft) as (folder, payload):
            doc = _restore(folder, payload)
            if doc.slot != draft.slot:
                raise ValueError(_BROKEN)
            rows = dict(doc.rows)
            for key in draft.implicit:
                row = rows.get(key)
                if (
                    not row
                    or row["kind"] not in doc.results
                    or row["kind"] in doc.prior_rigs
                    or doc.saved_mask & ATLAS_BITS[row["kind"]]
                ):
                    raise ValueError(_BROKEN)
                # Keep an edited original implicit if the same rig is still
                # available. Discarding this edit must not select a new file.
                if row == by_kind(self._original, row["kind"]):
                    del rows[key]
            # Never bind a previous session's edits to a potentially newer slot.
            return (
                replace(doc, slot=0, slot_revision=None, rows=rows),
                draft.scene,
                draft.tab,
            )

    def discard(self, draft):
        with self._open(draft) as (folder, _):
            (folder / "draft.json").unlink()
            _prune(folder)
        _remove_empty(folder)

    def _store(self, doc, scene, tab):
        if self.folder.resolve() != self.folder or not _valid_view(scene, tab):
            raise ValueError("자동 복구 위치와 장면을 확인하세요.")
        pointer = self.folder / "draft.json"
        if not doc.unsaved:
            pointer.unlink(missing_ok=True)
            self._previous.clear()
            self._previous_owner = None
            self._stamps.clear()
            _prune(self.folder)
            return
        # Persist only implicit original rigs that actually received paint.
        # A later game update must not redirect the recovered result to a new rig.
        owner = weakref.ref(doc)
        extra = {}
        for k in doc.results:
            if by_kind(doc.rows.values(), k) is None:
                row = by_kind(self._original, k)
                if row is not None:
                    extra[row["resource"]] = row
        if extra:
            doc = replace(doc, rows={**doc.rows, **extra})
        memo, blobs = {}, {}
        # Reuse identity-based hashes only while their owner lives. Holding
        # raw bytes in the hash cache would defeat history/cache eviction.
        prior_owner = self._previous_owner() if self._previous_owner else None
        previous = self._previous if prior_owner is not None else {}

        def encode(value):
            if isinstance(value, dict):
                if "$blob" in value or not all(isinstance(k, str) for k in value):
                    raise ValueError(_BROKEN)
                return {k: encode(v) for k, v in value.items()}
            if isinstance(value, (tuple, list)):
                return [encode(v) for v in value]
            if not isinstance(value, bytes):
                return value
            ident = id(value)
            digest = (
                memo.get(ident)
                or previous.get(ident)
                or hashlib.sha256(value).hexdigest()
            )
            memo[ident] = digest
            blobs[digest] = value
            return {"$blob": digest, "size": len(value)}

        try:
            state = {
                field.name: encode(getattr(doc, field.name)) for field in fields(doc)
            }
        finally:
            encode = None
            del prior_owner
        meta = {
            "schema": _SCHEMA,
            "session": self.folder.name,
            "leader": self.leader,
            "change": uuid.uuid4().hex,
            "updated": time.time(),
            "slot": doc.slot,
            "scene": scene,
            "tab": tab,
            "implicit": list(extra),
            "state": state,
        }
        raw = json.dumps(
            meta, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode()
        if len(raw) > _MAX_META or sum(map(len, blobs.values())) > _MAX_BYTES:
            raise ValueError("자동 복구 데이터가 크기 한도를 넘었습니다.")
        stamps = {}
        for digest, data in blobs.items():
            dest = self.folder / (digest + ".blob")
            stamp = _stamp(dest) if _plain(dest) else None
            if stamp is None or stamp != self._stamps.get(digest):
                _write(dest, data)
                stamp = _stamp(dest)
            stamps[digest] = stamp
        # A failed write leaves the last manifest and every blob it owns intact.
        _write(pointer, raw)
        self._previous = memo
        self._previous_owner = owner
        self._stamps = stamps
        _prune(self.folder, blobs)

    def _report(self, message):
        with self._condition:
            self._error = message

    def take_error(self):
        with self._condition:
            error, self._error = self._error, ""
            return error

    def _run(self):
        while True:
            with self._condition:
                current, self._pending = self._pending, None
                if current is None:
                    self._worker = None
                    self._condition.notify_all()
                    return
            try:
                self._store(*current)
            except Exception as exc:  # noqa: BLE001 - report background failures via take_error
                self._report(f"자동 복구 저장 실패 · {exc}")

    def submit(self, doc, scene, tab):
        with self._condition:
            if self._closed:
                return
            self._pending = (doc, scene, tab)
            if self._worker is None:
                self._worker = threading.Thread(
                    target=self._run, name="studio-recovery", daemon=True
                )
                try:
                    self._worker.start()
                except RuntimeError as exc:
                    self._worker = self._pending = None
                    self._report(f"자동 복구를 시작하지 못했습니다 · {exc}")

    def flush(self):
        with self._condition:
            self._condition.wait_for(lambda: self._worker is None)

    def save(self, doc, scene, tab):
        with self._condition:
            self.flush()
            if self._closed:
                raise RuntimeError("자동 복구 작업이 종료되었습니다.")
            self._store(doc, scene, tab)

    def close(self, *, keep=False):
        with self._condition:
            if self._closed:
                return
            self._closed = True
            if not keep:
                self._pending = None
            self.flush()
        self._previous.clear()
        try:
            if not keep and self.folder.resolve() == self.folder:
                (self.folder / "draft.json").unlink(missing_ok=True)
                _prune(self.folder)
        finally:
            self._lease.close()
        if not keep and self.folder.resolve() == self.folder:
            _remove_empty(self.folder)
