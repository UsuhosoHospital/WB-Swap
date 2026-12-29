"""Transfer named Spine 4.2 clips in memory with the studio's shared binary editor."""

import base64
import json
import sys
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path

import quickjs

from .rig import _sources

# The shared editor only reads text/arrayBuffer and concatenates byte slices.
# Expose those operations in a disposable JS context with no host callbacks.
_BRIDGE = r"""
globalThis.window = globalThis;
class TextEncoder {
    encode(name) {
        const utf8 = unescape(encodeURIComponent(name));
        return Uint8Array.from(utf8, c => c.charCodeAt(0));
    }
}
class Blob {
    constructor(parts) {
        this.bytes = new Uint8Array(parts.reduce((n, part) => n + part.byteLength, 0));
        let offset = 0;
        for (const part of parts) {
            this.bytes.set(part, offset);
            offset += part.byteLength;
        }
    }
    arrayBuffer() { return this.bytes.buffer; }
}
const sources = [];
function addSource(atlas, encoded) {
    const bytes = Uint8Array.fromBase64(encoded);
    sources.push({
        "rig.atlas": {text: () => atlas},
        "rig.skel": {arrayBuffer: () => bytes.buffer}
    });
}
let summary, output, failure;
function runTransfer(selection) {
    const jobs = new Map(JSON.parse(selection).map(([name, i]) => [name, sources[i]]));
    transferClips(sources[0], jobs).then(({files, ...detail}) => {
        output = new Uint8Array(files["rig.skel"].arrayBuffer()).toBase64();
        summary = JSON.stringify(detail);
    }).catch(error => { failure = String(error?.message || error); });
}
"""


@lru_cache(maxsize=1)
def _editor_source():
    script = Path(__file__).resolve().parent.parent / "motion-transfer.js"
    if not script.is_file() and getattr(sys, "frozen", False):
        script = Path(sys._MEIPASS) / "aura-studio/motion-transfer.js"
    return script.read_text("utf-8-sig")


def _single(files, ext):
    matches = [name for name in files if name.lower().endswith(ext)]
    if len(matches) != 1 or not files[matches[0]]:
        raise ValueError(f"{ext} 파일을 한 개 선택하세요.")
    return matches[0]


def transfer_clips(
    target_files: Mapping[str, bytes], jobs: Mapping[str, Mapping[str, bytes]]
) -> dict:
    """Map original clip names to donor file sets. Only the new .skel is replaced.

    The returned mapping contains files, changes, skipped, and animationStart.
    Run on a worker thread. The JS editor rereads its output before returning.
    """
    if not jobs:
        raise ValueError("이식할 동작을 선택하세요.")
    ctx = quickjs.Context()
    ctx.eval(_sources()[0])
    ctx.eval(_BRIDGE)
    ctx.eval(_editor_source())
    add_source = ctx.get("addSource")
    ids = {}

    def register(files):
        key = id(files)
        if key not in ids:
            atlas = files[_single(files, ".atlas")].decode("utf-8-sig")
            skel = files[_single(files, ".skel")]
            add_source(atlas, base64.b64encode(skel).decode("ascii"))
            ids[key] = len(ids)
        return ids[key]

    register(target_files)
    selection = [(name, register(files)) for name, files in jobs.items()]
    ctx.get("runTransfer")(json.dumps(selection))
    while ctx.execute_pending_job():
        pass
    if failure := ctx.eval("failure"):
        raise ValueError(failure)
    summary = ctx.eval("summary")
    if not summary:
        raise ValueError("동작 이식 결과를 확인할 수 없습니다.")
    result = json.loads(summary)
    skel_name = _single(target_files, ".skel")
    original = target_files[skel_name]
    updated = base64.b64decode(ctx.eval("output"), validate=True)
    start = result["animationStart"]
    if (
        not 32 <= start < min(len(original), len(updated))
        or original[:start] != updated[:start]
    ):
        raise ValueError("이식할 동작의 뼈대와 슬롯 정보를 확인하세요.")
    result["files"] = {**target_files, skel_name: updated}
    return result
