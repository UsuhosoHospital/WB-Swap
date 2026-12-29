"""In-process Spine pose sampling. Keep each Rig on its creating thread."""

import base64
import json
import math
import struct
import sys
from functools import cached_property, lru_cache
from pathlib import Path

import quickjs


@lru_cache(maxsize=1)
def _sources():
    root = Path(__file__).resolve().parent.parent
    roots = [root]
    if getattr(sys, "frozen", False):
        roots.append(Path(sys._MEIPASS) / "aura-studio")

    def source(name):
        path = next(
            (base / name for base in roots if (base / name).is_file()), root / name
        )
        return path.read_text("utf-8-sig")

    return (
        source("node_modules/@esotericsoftware/spine-core/dist/iife/spine-core.min.js"),
        source("native_studio/pose.js"),
    )


class Rig:
    def __init__(self, files: dict[str, bytes]):
        def single(ext):
            matches = [name for name in files if name.lower().endswith(ext)]
            if len(matches) != 1 or not files[matches[0]]:
                raise ValueError(f"{ext} 파일을 한 개 선택하세요.")
            return files[matches[0]]

        atlas, skel = single(".atlas"), single(".skel")
        self._ctx = ctx = quickjs.Context()
        for source in _sources():
            ctx.eval(source)
        info = json.loads(
            ctx.get("loadRig")(
                atlas.decode("utf-8-sig"), base64.b64encode(skel).decode("ascii")
            )
        )
        self.page = info["page"]
        self.width, self.height = info["width"], info["height"]
        # Math-only probes need no texture. A supplied texture must match the declared page.
        if any(key.lower().endswith(".png") for key in files):
            png = files.get(self.page, b"")
            if len(png) < 24 or not png.startswith(
                b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
            ):
                raise ValueError("배치표와 일치하는 PNG가 필요합니다 · " + self.page)
            if struct.unpack_from(">II", png, 16) != (self.width, self.height):
                raise ValueError("PNG 크기와 배치표가 다릅니다.")
        self.pma = info["pma"]
        self.physics = info["physics"]
        self.dark_slots = info["darkSlots"]
        self.skin = info["skin"]
        self.clips = info["clips"]
        self.regions = info["regions"]
        if not self.clips:
            raise ValueError("재생할 모션이 없습니다.")
        self.usage = info["usage"]
        self.refs = {
            (skin, slot, key): region for skin, slot, key, region in info["refs"]
        }
        self._duration = {clip["name"]: clip["duration"] for clip in self.clips}
        self._bounds = {}
        self._frame = ctx.get("frame")
        self._spans = ctx.get("frameSpans")
        self._raw = b""
        self._parts = []
        self.visible = set()

    @cached_property
    def uvs(self) -> dict[str, bytes]:
        """Unclipped atlas mesh triangles in normalized UV pairs, independent of playback."""
        encoded = json.loads(self._ctx.get("meshUVs")())
        return {name: base64.b64decode(raw) for name, raw in encoded.items()}

    def clip_usage(self, names):
        """Include every attachment key, even if the pose never sampled it."""
        return json.loads(self._ctx.get("clipParts")(json.dumps(list(names))))

    def bounds(self, name: str) -> tuple[float, float, float]:
        if name not in self._duration:
            raise KeyError(name)
        if name not in self._bounds:
            self._bounds[name] = tuple(json.loads(self._ctx.get("bounds")(name)))
        return self._bounds[name]

    def buffers(self, name, time, elapsed=None):
        """Keep triangles contiguous through GL upload. Only slice for editing."""
        if not math.isfinite(time):
            raise ValueError("재생 시간을 확인하세요.")
        t = min(max(float(time), 0.0), self._duration[name])
        raw = base64.b64decode(self._frame(name, t, elapsed))
        spans = json.loads(self._spans())
        self.visible = {s[0] for s in spans}
        self._raw, self._parts = raw, spans
        batches = []
        start = 0
        for i, span in enumerate(spans):
            blend, end = span[1:3]
            dark = tuple(span[3]) if len(span) > 3 else (0.0, 0.0, 0.0)
            if (
                i + 1 == len(spans)
                or spans[i + 1][1] != blend
                or spans[i + 1][3:] != span[3:]
            ):
                batches.append((blend, start // 32, (end - start) // 32, dark))
                start = end
        return raw, batches, self.visible

    def frame(self, name: str, time: float, elapsed=None):
        raw, batches, _ = self.buffers(name, time, elapsed)
        return [
            (mode, raw[first * 32 : (first + count) * 32])
            for mode, first, count, _ in batches
        ]

    @property
    def mesh_order(self) -> list[tuple[str, bytes]]:
        """Last frame's individual meshes in exact slot order, including repeated regions."""
        result = []
        start = 0
        for region, _, end, *_ in self._parts:
            result.append((region, self._raw[start:end]))
            start = end
        return result

    @property
    def meshes(self) -> dict[str, bytes]:
        groups = {}
        for region, vertices in self.mesh_order:
            groups[region] = groups.get(region, b"") + vertices
        return groups
