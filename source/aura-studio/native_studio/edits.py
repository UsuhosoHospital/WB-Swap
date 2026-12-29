"""Copy-on-write PNG edits. All coordinates refer to the packed atlas page."""

import json
import re
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageChops


def _png_name(files):
    names = [name for name in files if name.lower().endswith(".png")]
    if not names:
        raise ValueError("PNG 이미지가 없습니다.")
    layouts = [data for key, data in files.items() if key.lower().endswith(".atlas")]
    if len(layouts) > 1:
        raise ValueError("모션 배치표를 한 개 선택하세요.")
    if layouts:
        # Bundle texture order is arbitrary. The Spine page header is authoritative.
        page = layouts[0].decode("utf-8-sig").strip().partition("\n")[0].strip()
        names = [name for name in names if name.casefold() == page.casefold()]
        if not names:
            raise ValueError("모션 배치표의 PNG를 찾을 수 없습니다 · " + page)
    if len(names) != 1:
        raise ValueError("기준 PNG를 구분할 수 없습니다. 모션 배치표와 이미지 이름을 확인하세요.")
    return names[0]


def atlas_png(files) -> bytes:
    return bytes(files[_png_name(files)])


def with_png(row, png: bytes) -> dict:
    """Keep the original row, including any undo snapshots, intact."""
    files = row["files"].copy()
    files[_png_name(files)] = bytes(png)
    return dict(row, files=files)


def _image(data: bytes) -> Image.Image:
    with Image.open(BytesIO(data), formats=["PNG"]) as source:
        if source.mode == "RGBA":
            source.load()
            return source
        return source.convert("RGBA")


def _encode(image: Image.Image) -> bytes:
    stream = BytesIO()
    image.save(stream, "PNG", compress_level=2)
    return stream.getvalue()


def _layout(row):
    layouts = [value for name, value in row["files"].items() if name.lower().endswith(".atlas")]
    if len(layouts) > 1 or (not layouts and row.get("kind") in ("class", "vs")):
        raise ValueError("모션 배치표를 한 개 선택하세요.")
    return layouts[0] if layouts else None


def _is_pma(layout):
    return bool(layout and re.search(rb"(?im)^[ \t]*pma[ \t]*:[ \t]*true[ \t]*\r?$", layout))


def overlay_files(current_row, incoming_row, *, cancel=None) -> dict:
    layout = _layout(current_row)
    if layout != _layout(incoming_row):
        raise ValueError("모션 배치가 다릅니다. 교체하기를 사용하세요.")
    base = _image(atlas_png(current_row["files"]))
    layer = _image(atlas_png(incoming_row["files"]))
    if base.size != layer.size:
        raise ValueError("이미지 크기가 다릅니다. 교체하기를 사용하세요.")
    pma = _is_pma(layout)
    # Work on the freshly decoded base. Temporary channels and layers never
    # grow to the size of an entire 8K atlas.
    step = max(1, 262144 // base.width)
    for top in range(0, base.height, step):
        if cancel is not None:
            cancel()
        box = (0, top, base.width, min(top + step, base.height))
        fg, bg = layer.crop(box), base.crop(box)
        if pma:
            # Premultiplied source-over attenuates only the background.
            clear = Image.new("RGBA", fg.size)
            alpha = fg.getchannel("A")
            behind = Image.composite(clear, bg, alpha)
            visible = Image.composite(fg, clear, alpha.point([0] + [255] * 255))
            merged = ImageChops.add(visible, behind)
        else:
            merged = Image.alpha_composite(bg, fg)
        base.paste(merged, box)
    del layer
    result = with_png(current_row, _encode(base))
    if current_row.get("origin") and incoming_row.get("origin") and current_row["origin"] != "직접 선택":
        result["origin"] = f"{current_row['origin']}+{incoming_row['origin']}"
    return result


def _box(region, size):
    angle = region.get("degrees", 0)
    if angle not in (0, 90, 180, 270):
        raise ValueError("지원하지 않는 아틀라스 방향입니다.")
    x, y, w, h = (region[key] for key in ("x", "y", "width", "height"))
    if angle in (90, 270):
        w, h = h, w
    if (
        any(type(v) is not int for v in (x, y, w, h))
        or min(x, y) < 0
        or min(w, h) < 1
        or x + w > size[0]
        or y + h > size[1]
    ):
        raise ValueError("부품이 아틀라스 경계를 벗어납니다.")
    return x, y, x + w, y + h


def replace_region(atlas: bytes, region: dict, png: bytes, *, pma=False, regions=(), uvs=None, cancel=None) -> bytes:
    """Replace only owned texels. External PNGs are upright, straight-alpha artwork."""
    import numpy as np
    from . import tools

    if cancel is not None:
        cancel()
    if not all(data.startswith(b"\x89PNG\r\n\x1a\n") for data in (atlas, png)):
        raise ValueError("아틀라스와 부품은 PNG 이미지여야 합니다.")
    page = tools._image(atlas)
    size = page.shape[1], page.shape[0]
    box = _box(region, size)
    part = tools._image(png)
    if part.shape[:2] != (region["height"], region["width"]):
        raise ValueError(f"부품 크기를 {region['width']} × {region['height']}로 맞춰주세요.")
    # Only restore the storage orientation removed during export.
    part = np.rot90(part, region.get("degrees", 0) // 90)
    mask = tools.replacement_mask(region, box, size, regions, uvs, cancel)
    x, y, right, bottom = box
    dest = page[y:bottom, x:right]
    changed = False
    for rows in tools._strips(*part.shape[:2], cancel):
        source = part[rows]
        old = dest[rows]
        if pma:
            # Preserve literal bytes of unchanged pixels, including hidden RGB
            # in legacy artwork that cannot be recovered from a straight PNG.
            old = old.copy()
            tools._alpha(old, False)
        write = np.any(old != source, axis=2)
        if mask is not None:
            write &= mask[rows]
        if write.any():
            if pma:
                source = source.copy()
                tools._alpha(source, True)
            dest[rows][write] = source[write]
            changed = True
    if not changed:
        return atlas
    del part, source, mask
    if cancel is not None:
        cancel()
    return tools._png(page)


def restore_scene(raw: bytes, edited: bytes, regions: list[dict], restore_names: set[str]) -> bytes:
    if not restore_names:
        return edited
    before, page = _image(raw), _image(edited)
    if before.size != page.size:
        raise ValueError("복원할 부품 이미지 크기를 확인하세요.")
    targets, protected = [], []
    for region in regions:
        group = targets if region["name"] in restore_names else protected
        group.append(_box(region, page.size))

    changed = False
    for box in targets:
        x, y, right, bottom = box
        # An alias or partial intersection protects the whole target cell.
        if any(a < right and x < c and b < bottom and y < d for a, b, c, d in protected):
            continue
        page.paste(before.crop(box), box)
        changed = True
    return _encode(page) if changed else edited


def export_parts(folder, files, regions, selected: set[str], *, pma=None, cancel=None) -> Path:
    """Publish a fresh folder with upright PNGs and the original packing data."""
    from .parts import crop_many

    chosen = [r for r in regions if r["name"] in selected]
    if not chosen:
        raise ValueError("저장할 부품을 선택하세요.")
    png = atlas_png(files)
    if pma is None:
        pma = _is_pma(_layout({"files": files}))
    if cancel is not None:
        cancel()
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    records = []
    with TemporaryDirectory(dir=folder) as temp:
        staging = Path(temp) / "parts"
        staging.mkdir()
        images = crop_many(png, chosen, pma=pma, cancel=cancel)
        for index, (region, data) in enumerate(zip(chosen, images, strict=True), 1):
            # The numeric prefix handles duplicates and Windows device names.
            stem = re.sub(r"[^\w-]", "_", region["name"])[:90]
            filename = f"{index:03}_{stem}.png"
            (staging / filename).write_bytes(data)
            records.append(dict(region, n=filename, rotation=region.get("degrees", 0)))
        (staging / "layout.json").write_text(
            json.dumps({"regions": records, "pma": False, "sourcePma": pma}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        target = folder / "parts"
        number = 1
        while target.exists():
            number += 1
            target = folder / f"parts-{number}"
        if cancel is not None:
            cancel()
        return staging.rename(target)
