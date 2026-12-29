"""In-process adapter for the studio's verified resource readers and slot store."""

import hashlib
import json
import struct
import threading
from concurrent.futures import CancelledError, ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path


class SlotConflict(ValueError):
    """The target visible when editing began is no longer the current one."""


class SaveResult(str):
    """The commit is final even when discovering unrelated slots later fails."""
    def __new__(cls, revision, rows, info, refresh_error=""):
        result = str.__new__(cls, revision)
        result.revision = str(revision)
        result.rows = rows
        result.info = info
        result.refresh_error = refresh_error
        return result


def _version(files):
    digest = hashlib.sha256()
    for name, payload in files.items():
        encoded = name.encode()
        digest.update(struct.pack("<II", len(encoded), len(payload)))
        digest.update(encoded)
        digest.update(payload)
    return digest.hexdigest()


def _check_slot(n, *, write=False):
    if type(n) is not int or not (1 if write else 0) <= n <= 5:
        raise ValueError("저장과 삭제는 1~5번 모드만 가능합니다." if write else "잘못된 모드 번호입니다.")


def _unpack(data):
    """Inverse of studio.pack. Return a new editable mapping for each caller."""
    files = {}
    pos = 0
    while pos < len(data):
        if pos + 8 > len(data):
            raise ValueError("리소스 파일 목록이 손상되었습니다.")
        length, size = struct.unpack_from("<II", data, pos)
        pos += 8
        if not length or not size or pos + length + size > len(data):
            raise ValueError("리소스 파일 크기를 확인하세요.")
        name = data[pos : pos + length].decode()
        pos += length
        if name in files:
            raise ValueError("중복된 리소스 파일입니다 · " + name)
        files[name] = data[pos : pos + size]
        pos += size
    return files


def _save_files(row):
    files = row["files"]
    if row["kind"] not in ("class", "vs"):
        return {"input.png": files.get("input.png")}
    name = row["name"]
    # Extra pages in the game bundle are preserved by studio_save._bundle.
    # Only the editable main page and its two scripts belong in state.bin.
    if row.get("origin") != "직접 선택":
        return {name + ext: files.get(name + ext) for ext in (".png", ".atlas", ".skel")}

    def unique(ext):
        matches = [data for key, data in files.items() if key.casefold().endswith(ext)]
        if len(matches) != 1:
            raise ValueError("모션 파일을 한 개씩 선택하세요 · " + ext)
        return matches[0]

    atlas = unique(".atlas").decode("utf-8-sig")
    lines = atlas.strip().splitlines()
    page = lines[0].strip() if lines else ""
    matches = [data for key, data in files.items() if key.casefold() == page.casefold()]
    if not page.casefold().endswith(".png") or len(matches) != 1:
        raise ValueError("배치표에 지정된 PNG를 확인하세요.")
    return {
        name + ".atlas": atlas.replace(page, name + ".png", 1).encode(),
        name + ".png": matches[0],
        name + ".skel": unique(".skel"),
    }


class Backend:
    def __init__(self):
        # Construct on the app's worker after the launcher sets the leader and paths.
        import studio

        self._studio = studio
        self._info_lock = threading.RLock()
        self._history_tokens = {}
        with studio.lock:
            self.info = studio.info()
        self._expected = self.info["revisions"].copy()

    @property
    def info(self):
        # Always replace the complete snapshot. Never edit a published list in place.
        with self._info_lock:
            return self._info

    @info.setter
    def info(self, value):
        with self._info_lock:
            self._info = value

    def _check_revision(self, n):
        if not n:
            return ""
        if error := self.info.get("slotErrors", {}).get(n):
            raise ValueError(error)
        st = self._studio
        revision = self._expected.get(n, "")
        if st.studio_save.current(st.lid, n) != revision:
            raise SlotConflict("다른 창에서 변경한 모드입니다. 다른 번호에 저장하거나 최신 모드를 확인하세요.")
        return revision

    def _write_revision(self, n, before, expected_revision=None):
        # The confirmation covers only the version visible when the job was queued.
        current = self._check_revision(n)
        if expected_revision is not None and current != expected_revision:
            # Undo can restore a document after every original row was replaced.
            # The destination belongs to that document, independent of its sources.
            raise SlotConflict("이 작업을 열었을 때와 대상 모드가 다릅니다. 다른 번호에 저장하세요.")
        if (current != before["revisions"].get(n, "") or
                self.info["deleteTokens"].get(n) != before["deleteTokens"].get(n)):
            raise SlotConflict("대상 모드가 변경되었습니다. 다시 선택하세요.")
        return current

    def refresh_slot(self, n):
        """Explicit opt-in to the latest target. Existing document snapshots stay valid."""
        _check_slot(n, write=True)
        st = self._studio
        with st.lock:
            info = st.info()
            self.info = info
            self._expected[n] = info["revisions"].get(n, "")
            return info

    def _snapshot(self, n):
        _check_slot(n)
        st = self._studio
        with st.lock:
            revision = self._check_revision(n)
            items = contents = None
            if n == 0:
                rows = st.originals()
            elif revision:
                folder = st.studio_save._slot(st.lid, n) / revision
                contents = st.studio_save._contents(folder)
                rows, _, items, _ = contents
            elif n <= len(st.variants):
                items = st.variants[n - 1]["items"]
                rows = st.mod_slots.describe(st.variants[n - 1], st.lid)
            else:
                rows = []
            self._check_revision(n)
            descriptors = [
                dict(deepcopy(row), n=n, i=i, origin=str(n) if n else "원본", sourceRevision=revision)
                for i, row in enumerate(rows)
            ]
            return descriptors, items, revision, contents

    def list_rows(self, n: int) -> list[dict]:
        """Metadata only. Indices refer to the complete slot, even for partial loads."""
        return self._snapshot(n)[0]

    def load(self, n: int, indices=None, *, cancel=None, progress=None) -> list[dict]:
        return self._read(n, indices, None, cancel=cancel, progress=progress)

    def validate(self, n: int, rows: list[dict], *, cancel=None, progress=None) -> list[dict]:
        return self._read(n, None, rows, cancel=cancel, progress=progress)

    def _read(self, n, indices, cached, *, cancel=None, progress=None):
        def check_cancel():
            if cancel is not None and (cancel() if callable(cancel) else cancel.is_set()):
                raise CancelledError("불러오기를 취소했습니다.")

        check_cancel()
        rows, items, revision, contents = self._snapshot(n)
        if cached is not None and (
            len(cached) != len(rows)
            or any(any(old.get(k) != v for k, v in row.items()) for row, old in zip(rows, cached))
        ):
            raise ValueError("모드 목록이 변경되었습니다. 다시 불러오세요.")
        if indices is not None:
            indices = list(indices)
            if any(type(i) is not int or not 0 <= i < len(rows) for i in indices):
                raise ValueError("불러올 리소스 번호를 확인하세요.")
            rows = [rows[i] for i in indices]
        if not rows:
            return []
        st = self._studio

        def read(row):
            check_cancel()
            i = row["i"]
            old = cached[i] if cached is not None else None
            if not n:
                data, version, dependency = st.game_response(row, include_dependency=True)
                if dependency:
                    row["readOnly"] = "연결된 파일에 있는 모션은 미리보기만 가능합니다."
                if old is not None:
                    if old.get("version") != version or old.get("readOnly") != row.get("readOnly"):
                        raise ValueError("게임 리소스가 변경되었습니다. 다시 불러오세요.")
                    return old
                return dict(row, files=_unpack(data), version=version)

            with st._work_slots:
                check_cancel()
                item, raw, override = st.mod_slots.source_bytes(items[i])
                if old is not None:
                    previous = old.get("sourceSnapshot", {})
                    if (previous.get("item", {}).get("source_sha") != item["source_sha"]
                            or bool(previous.get("override")) != override):
                        raise ValueError("모드의 원본 또는 교체 이미지가 변경되었습니다. 다시 불러오세요.")
                    if not revision or override:
                        # Identical verified raw input. No second Unity decode or PNG encoding.
                        return old
                if revision and not override:
                    files = st.studio_save._assets(Path(item["source"]).parent, i, contents)
                else:
                    files = st.mod_slots.decode_assets(item, raw, st.png)
                version = _version(files)
                if old is not None:
                    if old.get("version") != version:
                        raise ValueError("저장한 내용이 변경되었습니다. 다시 불러오세요.")
                    return old
                snapshot = st.studio_save.source_snapshot(item, raw, files, n, revision)
                if override:
                    snapshot["override"] = True
                return dict(row, files=files, version=version, sourceSnapshot=snapshot)

        # Stop queued work cooperatively. Running decoders finish before their
        # in-memory results or temporary views can be released.
        with ThreadPoolExecutor(min(st.WORKERS, len(rows)), thread_name_prefix="studio-read") as pool:
            result = []
            for row in pool.map(read, rows):
                check_cancel()
                result.append(row)
                if progress is not None:
                    progress(len(result), len(rows))
        with st.lock:
            if self._check_revision(n) != revision or (
                not revision and items is not None and st.variants[n - 1]["items"] is not items
            ):
                raise ValueError("읽는 동안 모드가 변경되었습니다. 다시 불러오세요.")
        return result

    def _committed(self, n, revision, rows):
        """Only refresh the library after rebinding the edited rows to the new ID."""
        st = self._studio
        for row in rows:
            row["version"] = _version(row["files"])
        self._history_tokens.pop(n, None)
        if revision:
            self._expected[n] = str(revision)
        else:
            self._expected.pop(n, None)
        warnings = [getattr(revision, "warning", "")]
        try:
            info = st.info()
        except Exception as exc:
            warnings.append("목록 갱신 실패 · " + str(exc))
            info = deepcopy(self.info)
            info["deleteTokens"].pop(n, None)
            info.get("slotErrors", {}).pop(n, None)
            if revision:
                info["revisions"][n] = str(revision)
            else:
                info["revisions"].pop(n, None)
                info["imported"] = [i for i in info["imported"] if i != n]
            while len(info["slots"]) < n:
                info["slots"].append([])
            info["slots"][n - 1] = [
                {key: row[key] for key in ("resource", "kind", "name", "custom", "partNotes") if key in row}
                for row in rows
            ]
        if info.get("slotErrors", {}).get(n):
            warnings.append(info["slotErrors"][n])
        elif info["revisions"].get(n, "") != revision:
            warnings.append("작업 직후 다른 창에서 대상 모드가 변경되었습니다. 최신 목록을 확인하세요.")
        self.info = info
        return SaveResult(revision, rows, info, " · ".join(x for x in warnings if x))

    def save(self, n: int, rows: list[dict], *, expected_revision=None, cancel=None,
             progress=None, begin_commit=None) -> SaveResult:
        _check_slot(n, write=True)
        st = self._studio
        before = self.info
        control = st.studio_save._SaveControl(cancel, progress, None)
        control.report(0, "저장할 작업 확인 중…")
        with st.lock:
            control.check()
            revision = self._write_revision(n, before, expected_revision)
            meta, files, snapshots = [], {}, {}
            targets = {}
            fields = ("resource", "name", "kind", "origin", "partNotes", "motionTransfer",
                      "animationStart", "sourceRevision")
            for i, row in enumerate(rows):
                control.report(1 + 4 * i / len(rows), "저장 파일 목록 확인 중…")
                if row.get("readOnly"):
                    raise ValueError(row["readOnly"])
                item = {key: row[key] for key in fields if key in row}
                origin = str(item.get("origin", "")).partition("+")[0]
                if origin.isdigit():
                    source = int(origin)
                    _check_slot(source, write=True)
                    snapshot = row.get("sourceSnapshot")
                    if snapshot is not None:
                        if not isinstance(snapshot, dict):
                            raise ValueError("기준 모드 정보가 올바르지 않습니다.")
                        snapshots[i] = snapshot
                        if source == n:
                            if item.get("sourceRevision", "") != revision:
                                raise SlotConflict("대상 모드가 변경되었습니다. 다른 번호에 저장하세요.")
                            targets[row["resource"]] = snapshot["item"]["source_sha"]
                    else:
                        # Compatibility for old documents without a verified baseline.
                        current = self._check_revision(source)
                        if item.setdefault("sourceRevision", current) != current:
                            raise ValueError("기준 모드가 변경되었습니다. 다시 불러오세요.")
                        if not current and row.get("version"):
                            source_items = st.variants[source-1]["items"] if source <= len(st.variants) else ()
                            base = next((r for r in source_items if r["stable_name"] == row["resource"]), None)
                            if base is None or st.mod_response(base)[1] != row["version"]:
                                raise ValueError("기준 모드 파일이 변경되었습니다. 다시 불러오세요.")
                meta.append(item)
                for name, data in _save_files(row).items():
                    if not data:
                        raise ValueError("저장에 필요한 파일 누락 · " + name)
                    files[f"{i}/{name}"] = data

            def check_target():
                if revision:
                    folder = st.studio_save._slot(st.lid, n) / revision
                    entries = st.studio_save._contents(folder)[2]
                else:
                    entries = st.variants[n-1]["items"] if n <= len(st.variants) else ()
                found = set()
                for entry in entries:
                    control.check()
                    name = entry["stable_name"]
                    if name in targets:
                        effective, _, _ = st.mod_slots.source_bytes(entry)
                        if effective["source_sha"] != targets[name]:
                            raise SlotConflict("교체 이미지가 변경되었습니다. 다른 번호에 저장하세요.")
                        found.add(name)
                    elif not revision:
                        st.mod_slots.original(entry)
                if found != targets.keys():
                    raise SlotConflict("대상 모드의 파일이 변경되었습니다. 다른 번호에 저장하세요.")

            files["meta.json"] = json.dumps({"revision": revision, "rows": meta}, allow_nan=False).encode()
            receipt = []
            saved = st.studio_save.save(
                st.lid, n, st.studio_save.PackedState(files), st.originals(), st.rawasset, st.catalog(),
                variants=st.variants, snapshots=snapshots, receipt=receipt, check_target=check_target,
                cancel=cancel, progress=progress, begin_commit=begin_commit,
            )
            return self._committed(n, saved, receipt)

    def delete(self, n: int, *, expected_revision=None) -> SaveResult:
        _check_slot(n, write=True)
        st = self._studio
        before = self.info
        with st.lock:
            revision = self._write_revision(n, before, expected_revision)
            token = before["deleteTokens"].get(n)
            if not token:
                raise ValueError("휴지통으로 옮길 수 없는 모드입니다.")
            st.studio_save.delete_mod(st.lid, n, st.variants, revision, token)
            return self._committed(n, "", [])

    def history(self, n: int):
        _check_slot(n, write=True)
        st = self._studio
        with st.lock:
            token = st.studio_save.pointer_token(st.lid, n)
            rows = st.studio_save.history(st.lid, n)
            if token != st.studio_save.pointer_token(st.lid, n):
                raise ValueError("이전 저장본을 확인하는 동안 번호가 변경되었습니다. 다시 확인하세요.")
            self._history_tokens[n] = token
            return [dict(row, pointerToken=token) for row in rows]

    def restore(self, n: int, revision: str, *, expected_token=None) -> SaveResult:
        _check_slot(n, write=True)
        st = self._studio
        token = self._history_tokens.get(n) if expected_token is None else expected_token
        with st.lock:
            receipt = []
            saved = st.studio_save.restore(
                st.lid, n, revision, token,
                variants=st.variants, receipt=receipt,
            )
            return self._committed(n, saved, receipt)

    def prune(self, n: int, keep=3, max_bytes=1024**3, *, expected_token=None) -> int:
        _check_slot(n, write=True)
        st = self._studio
        token = self._history_tokens.get(n) if expected_token is None else expected_token
        with st.lock:
            return st.studio_save.prune(
                st.lid, n, token, keep=keep, max_bytes=max_bytes,
            )
