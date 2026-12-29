"""Copy-on-write edits. Comparison, committed pixels and pending results are distinct."""

import math
import re
from dataclasses import dataclass, field, replace

from .edits import atlas_png, overlay_files, restore_scene, with_png

SCENES = {"class": "전투", "vs": "대전 시작", "excite": "진화 모션"}
BITS = {"class": 1, "vs": 4, "excite": 2}
ATLAS_BITS = {"class": 3, "vs": 4}


def kind(scene):
    return "vs" if scene == "vs" else "class"


def by_kind(rows, k):
    return next((r for r in rows if r["kind"] == k), None)


def _missing_atlases(rows):
    """Count only actual Spine sets. Low-resolution stills are not atlas pages."""
    supplied = {r["kind"] for r in rows}
    return sum(bits for k, bits in ATLAS_BITS.items() if k not in supplied)


def _base_rows(rows, prior_rigs):
    """A borrowed rig over an implicit original isn't an inherited mod file."""
    for row in rows:
        base = prior_rigs.get(row["kind"], row)
        if base is not None:
            yield base


def _revision(rows):
    revisions = {row.get("sourceRevision", "") for row in rows}
    if len(revisions) > 1:
        raise ValueError("같은 모드의 서로 다른 저장본을 함께 불러올 수 없습니다.")
    return next(iter(revisions), "")


class _FrozenDict(dict):
    """Read-only mapping with dict compatibility for the resource adapters."""

    def _readonly(self, *_args, **_kwargs):
        raise TypeError("편집 기록을 직접 변경할 수 없습니다.")

    __setitem__ = __delitem__ = __ior__ = _readonly
    clear = pop = popitem = setdefault = update = _readonly

    def __deepcopy__(self, memo):
        return self


def _freeze(value):
    if isinstance(value, _FrozenDict):
        return value
    if isinstance(value, dict):
        return _FrozenDict((k, _freeze(v)) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(v) for v in value)
    if isinstance(value, (memoryview, bytearray)):
        return bytes(value)
    return value


def _export(value):
    if isinstance(value, dict):
        return {k: _export(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [_export(v) for v in value]
    return value


def _position(value):
    if value is None:
        return None
    if (
        not isinstance(value, (tuple, list))
        or len(value) != 3
        or not all(type(v) in (int, float) and math.isfinite(v) for v in value)
        or value[0] <= 0
    ):
        raise ValueError("양의 단일 배율과 올바른 위치가 필요합니다.")
    return tuple(value)


@dataclass(frozen=True)
class State:
    slot: int = 0
    rows: dict = field(default_factory=dict)
    results: dict = field(default_factory=dict)
    mask: int = 0
    image: bytes = None
    caption: str = ""
    place: tuple = None
    other_places: dict = field(default_factory=dict)
    dirty: bool = False
    # Comparison images survive a save. Discard restores the last loaded
    # or committed row, including a rig temporarily replaced by a projection.
    references: dict = field(default_factory=dict)
    saved_mask: int = 0
    pending_mask: int = 0
    rows_dirty: bool = False
    manual_scopes: dict = field(default_factory=dict)
    # Input selection is global. A manual position belongs to one scene.
    picture_pending: bool = False
    moved_mask: int = 0
    used_mask: int = 0
    # Revision of the destination slot, independent of each imported source.
    slot_revision: str | None = None
    # A full import keeps unmatched rows for editing. Neither those inherited
    # rows nor the implicit game rig belongs to the newly selected mod.
    missing_atlases: int | None = None
    # First row replaced by a pending motion placement, or None if implicit.
    # The borrowed row in rows is the reference for the pending pixels.
    prior_rigs: dict = field(default_factory=dict)

    def __post_init__(self):
        if type(self.slot) is not int or not 0 <= self.slot <= 5:
            raise ValueError("모드 번호를 확인하세요.")
        if not isinstance(self.prior_rigs, dict):
            raise ValueError("이식 전 모션 정보를 확인하세요.")
        if self.missing_atlases is None:
            base = _base_rows(self.rows.values(), self.prior_rigs)
            missing = _missing_atlases(base) if self.slot else 0
            object.__setattr__(self, "missing_atlases", missing)
        if type(self.missing_atlases) is not int or self.missing_atlases not in (
            0,
            3,
            4,
            7,
        ):
            raise ValueError("모션 분해본 정보를 확인하세요.")
        if not self.slot:
            object.__setattr__(self, "slot_revision", None)
        elif self.slot_revision is None:
            object.__setattr__(self, "slot_revision", "")
        elif not isinstance(self.slot_revision, str) or (
            self.slot_revision and not re.fullmatch(r"[0-9a-f]{32}", self.slot_revision)
        ):
            raise ValueError("모드 저장 기록을 확인하세요.")
        for mask in (
            self.mask,
            self.saved_mask,
            self.pending_mask,
            self.moved_mask,
            self.used_mask,
        ):
            if type(mask) is not int or not 0 <= mask <= 7:
                raise ValueError("편집 장면을 확인하세요.")
        # Support pre-existing callers constructing a pending result directly.
        if self.mask and not self.saved_mask and not self.pending_mask:
            object.__setattr__(self, "pending_mask", self.mask)
        if (
            self.mask != (self.pending_mask | self.saved_mask)
            or self.used_mask & ~self.pending_mask
            or set(self.results)
            != {k for k, bits in ATLAS_BITS.items() if bits & self.mask}
            or not set(self.references) <= set(self.results)
        ):
            raise ValueError("편집 결과와 장면 정보가 일치하지 않습니다.")
        for k, prior in self.prior_rigs.items():
            bits = ATLAS_BITS.get(k, 0)
            current = by_kind(self.rows.values(), k)
            if (
                not bits & self.pending_mask
                or current is None
                or (prior is None and bits & self.saved_mask)
                or (
                    prior is not None
                    and (
                        not isinstance(prior, dict)
                        or prior.get("kind") != k
                        or prior.get("resource") != current["resource"]
                    )
                )
            ):
                raise ValueError("이식 전 모션과 현재 장면이 일치하지 않습니다.")
        if self.dirty and not self.pending_mask:
            object.__setattr__(self, "rows_dirty", True)
        object.__setattr__(self, "dirty", bool(self.rows_dirty or self.pending_mask))
        object.__setattr__(self, "place", _position(self.place))
        if not set(self.other_places) <= set(SCENES):
            raise ValueError("저장한 위치의 장면을 확인하세요.")
        places = {
            k: _position(v) for k, v in self.other_places.items() if v is not None
        }
        object.__setattr__(self, "other_places", _FrozenDict(places))
        for attr in (
            "rows", "references", "results", "manual_scopes", "image", "prior_rigs"
        ):
            object.__setattr__(self, attr, _freeze(getattr(self, attr)))

    @property
    def workspace_dirty(self):
        return bool(
            (self.picture_pending and not self.used_mask)
            or self.moved_mask & ~self.used_mask
        )

    @property
    def unsaved(self):
        return self.dirty or self.workspace_dirty

    def needs_atlas(self, scene):
        # A pending placement supplies only the scenes it actually covers.
        # Discarding it must reveal the original missing-sheet state again.
        return bool(self.missing_atlases & BITS[scene] & ~self.mask)

    def with_picture(self, png, caption, scene):
        if scene not in SCENES or not png:
            raise ValueError("입력 이미지와 장면을 확인하세요.")
        return replace(
            self,
            image=bytes(png),
            caption=caption,
            place=None,
            other_places={},
            picture_pending=True,
            moved_mask=0,
            used_mask=0,
        )

    def moved(self, place, scene):
        bit = BITS[scene]
        if place is None:
            raise ValueError("위치를 확인하세요.")
        return replace(
            self,
            place=place,
            moved_mask=self.moved_mask | bit,
            used_mask=self.used_mask & ~bit,
        )

    def switch_scene(self, old, new):
        if old not in SCENES or new not in SCENES:
            raise ValueError("전환할 장면을 확인하세요.")
        if old == new:
            return self
        places = {**self.other_places, old: self.place}
        return replace(self, place=places.pop(new, None), other_places=places)

    def with_row(self, row):
        """A motion-track change doesn't consume or replace a pending atlas."""
        prior = dict(self.prior_rigs)
        # An independent track edit keeps this rig even if its paint is dropped.
        prior.pop(row["kind"], None)
        return replace(
            self,
            rows={**self.rows, row["resource"]: row},
            prior_rigs=prior,
            missing_atlases=self.missing_atlases & ~ATLAS_BITS.get(row["kind"], 0),
            dirty=True,
            rows_dirty=True,
        )

    def reference(self, k, row):
        return self.references.get(k) or atlas_png(row["files"])

    def merge(
        self,
        slot,
        incoming,
        partial=False,
        overlay=False,
        *,
        original=(),
        cancel=None,
        source_rows=None,
    ):
        incoming = list(incoming)
        if not incoming:
            return self if partial or slot else State()
        retain = slot or partial
        rows = dict(self.rows) if retain else {}
        prior = dict(self.prior_rigs) if retain else {}
        results = dict(self.results) if retain else {}
        refs = dict(self.references) if retain else {}
        scopes = dict(self.manual_scopes) if retain else {}
        mask = self.mask if retain else 0
        retained = {r["resource"] for r in _base_rows(rows.values(), prior)}
        # Automatic game fallback is only a reference. Never copy the whole
        # original inventory into the set of resources selected for saving.
        fallback = {row["resource"]: row for row in original} if overlay else {}
        composited = False
        chosen = None
        for row in incoming:
            if cancel is not None:
                cancel()
            key = row["resource"]
            k = row["kind"]
            retained.discard(key)
            if overlay:
                base = rows.get(key, fallback.get(key))
                if k in results:
                    if base is None:
                        raise ValueError(
                            "편집 중인 모션의 기준 파일을 다시 불러오세요."
                        )
                    # Bake the current edits into the composite before clearing
                    # the separate result, preserving the base rig's revision.
                    base = dict(with_png(base, results[k]), partNotes=[])
                if base is not None:
                    row = overlay_files(base, row, cancel=cancel)
                    composited = True
            rows[key] = row
            if k in ATLAS_BITS:
                prior.pop(k, None)
                results.pop(k, None)
                refs.pop(k, None)
                if k == "class":
                    scopes.clear()
                mask &= ~ATLAS_BITS[k]
            elif partial and chosen is None:
                chosen = row

        image, caption, place = None, "", None
        if chosen is not None:
            image, caption = chosen["files"]["input.png"], chosen["name"]
        elif partial:
            image, caption, place = self.image, self.caption, self.place
        keep_input = partial and chosen is None
        if not partial:
            missing = _missing_atlases(incoming) if slot else 0
        elif chosen is not None and not self.slot and source_rows is not None:
            # Importing just a portrait onto the original does not tell us
            # whether its source mod also offers an unselected Spine set.
            missing = (
                _missing_atlases(source_rows)
                & _missing_atlases(_base_rows(rows.values(), prior))
                if slot
                else 0
            )
        else:
            missing = self.missing_atlases & _missing_atlases(incoming)
        return State(
            slot=self.slot if partial else slot,
            slot_revision=self.slot_revision if partial else _revision(incoming),
            missing_atlases=missing,
            rows=rows,
            prior_rigs=prior,
            results=results,
            mask=mask,
            image=image,
            caption=caption,
            place=place,
            other_places=self.other_places if keep_input else {},
            rows_dirty=bool(partial or composited or retained),
            references=refs,
            saved_mask=self.saved_mask & mask,
            pending_mask=self.pending_mask & mask,
            manual_scopes=scopes,
            picture_pending=self.picture_pending if keep_input else False,
            moved_mask=self.moved_mask if keep_input else 0,
            used_mask=self.used_mask & mask if keep_input else 0,
        )

    def placed(self, k, png, bits, *, consume_input=False, part_name=None):
        if (
            k not in ATLAS_BITS
            or type(bits) is not int
            or not bits
            or bits & ~ATLAS_BITS[k]
            or not isinstance(png, (bytes, bytearray, memoryview))
            or not png
        ):
            raise ValueError("배치할 모션과 장면을 확인하세요.")
        scopes = self.manual_scopes
        if part_name and k == "class":
            scopes = {**scopes, part_name: scopes.get(part_name, 0) | bits}
        # Shared regions affect both scenes, but only the active scene's
        # input placement was used for this projection.
        if isinstance(consume_input, str):
            consumed = BITS.get(consume_input, 0)
            if not consumed & bits:
                raise ValueError("입력 이미지를 배치한 장면을 확인하세요.")
        else:
            consumed = bits if consume_input else 0
        return replace(
            self,
            results={**self.results, k: bytes(png)},
            mask=self.mask | bits,
            pending_mask=self.pending_mask | bits,
            manual_scopes=scopes,
            used_mask=self.used_mask | consumed,
        )

    def placed_motion(self, row, png, bits, scene):
        """Install the motion and its projected image as one discardable edit."""
        k = row["kind"]
        if scene not in SCENES or kind(scene) != k:
            raise ValueError("입력 이미지를 배치한 모션과 장면을 확인하세요.")
        placed = self.placed(k, png, bits, consume_input=scene)
        current = by_kind(self.rows.values(), k)
        if current == row:
            return placed
        if self.rows.get(row["resource"]) is not current:
            raise ValueError("기준 모션과 이식할 리소스가 일치하지 않습니다.")
        prior = dict(self.prior_rigs)
        prior.setdefault(k, current)
        return replace(
            placed, rows={**self.rows, row["resource"]: row}, prior_rigs=prior
        )

    def after_save(self, slot, items, *, original=()):
        """Rebind to the committed revision without losing the comparison image."""
        fallback = {row["resource"]: row for row in original}
        rows, refs, results = {}, {}, {}
        for item in items:
            key = item["resource"]
            k = item["kind"]
            if k in self.results:
                baseline = self.rows.get(key, fallback.get(key))
                if baseline is not None:
                    refs[k] = self.reference(k, baseline)
                results[k] = atlas_png(item["files"])
            rows[key] = item
        return replace(
            self,
            slot=slot,
            slot_revision=_revision(rows.values()),
            missing_atlases=_missing_atlases(rows.values()),
            rows=rows,
            prior_rigs={},
            results=results,
            references=refs,
            saved_mask=self.mask,
            pending_mask=0,
            dirty=False,
            rows_dirty=False,
            picture_pending=self.picture_pending and not self.used_mask,
            moved_mask=self.moved_mask & ~self.used_mask,
            used_mask=0,
            manual_scopes={},
        )

    def discard(self, mask, rig_for):
        drop = self.pending_mask & mask
        if not drop:
            return self
        rows = dict(self.rows)
        prior = dict(self.prior_rigs)
        results = dict(self.results)
        keep = self.pending_mask & ~drop
        for k, bits in ATLAS_BITS.items():
            if not drop & bits:
                continue
            if not keep & bits:
                if k in prior:
                    key = by_kind(rows.values(), k)["resource"]
                    previous = prior.pop(k)
                    if previous is None:
                        del rows[key]
                    else:
                        rows[key] = previous
                if self.saved_mask & bits:
                    row = by_kind(rows.values(), k)
                    results[k] = atlas_png(row["files"])
                else:
                    results.pop(k, None)
            else:
                rig, row = rig_for(k)
                usage = dict(rig.usage)
                for name, scope in self.manual_scopes.items():
                    usage[name] = usage.get(name, 0) | scope
                names = {n for n, b in usage.items() if b & drop and not b & keep}
                results[k] = restore_scene(
                    atlas_png(row["files"]), results[k], rig.regions, names
                )
        scopes = {n: b & keep for n, b in self.manual_scopes.items() if b & keep}
        return replace(
            self,
            rows=rows,
            prior_rigs=prior,
            results=results,
            mask=keep | self.saved_mask,
            pending_mask=keep,
            dirty=self.rows_dirty,
            used_mask=self.used_mask & ~drop,
            manual_scopes=scopes,
        )

    def output(self, rig_for):
        rows = dict(self.rows)
        for k, png in self.results.items():
            row = by_kind(rows.values(), k) or rig_for(k)[1]
            rows[row["resource"]] = {**with_png(row, png), "partNotes": []}
        return [_export(row) for row in rows.values()]
