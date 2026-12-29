"""In-memory registration, visible-UV projection and atlas editing for Studio."""

import math
from collections import defaultdict

import cv2 as cv
import numpy as np

import feature_fit
import studio_cache

N = 1400
_BLOCK_PIXELS = 131072


def _strips(height, width, cancel=None):
    """Bound scratch arrays independently of page size, including 8K sheets."""
    step = max(1, _BLOCK_PIXELS // width)
    for y in range(0, height, step):
        if cancel is not None:
            cancel()
        yield slice(y, min(height, y + step))


def _image(raw):
    try:
        a = cv.imdecode(np.frombuffer(raw, np.uint8), cv.IMREAD_UNCHANGED)
    except cv.error as exc:
        raise ValueError("이미지를 읽을 수 없습니다.") from exc
    if a is None:
        raise ValueError("이미지를 읽을 수 없습니다.")
    if a.dtype == np.uint16:
        a = (a >> 8).astype(np.uint8)
    if a.ndim == 2:
        return cv.cvtColor(a, cv.COLOR_GRAY2BGRA)
    return cv.cvtColor(a, cv.COLOR_BGR2BGRA) if a.shape[2] == 3 else a


def _png(a):
    ok, data = cv.imencode(".png", a, [cv.IMWRITE_PNG_COMPRESSION, 2])
    if not ok:
        raise ValueError("PNG를 만들 수 없습니다.")
    return data.tobytes()


def _bounds(image, cancel=None):
    height, width = image.shape[:2]
    left, top, right, bottom = width, height, 0, 0
    for rows in _strips(height, width, cancel):
        alpha = cv.extractChannel(image[rows], 3)
        x, y, w, h = cv.boundingRect(cv.threshold(alpha, 40, 255, cv.THRESH_BINARY)[1])
        if w and h:
            left, top = min(left, x), min(top, rows.start + y)
            right, bottom = max(right, x + w), max(bottom, rows.start + y + h)
    if right <= left or bottom <= top:
        raise ValueError("이미지에 보이는 부분이 없습니다.")
    return (left + right) / 2, (top + bottom) / 2, right - left, bottom - top


def _small(image, cancel=None):
    k = min(1.0, 1024 / max(image.shape[:2]))
    if k * min(image.shape[:2]) < 20:
        return None, k
    if k == 1:
        return image, k
    # Remove hidden RGB before area filtering. The feature detector only needs
    # luminance and coverage, so avoid copying a full-size four-channel image.
    gray = cv.cvtColor(image, cv.COLOR_BGRA2GRAY)
    for rows in _strips(*gray.shape, cancel):
        gray[rows][image[rows, :, 3] < 64] = 0
    gray = cv.resize(gray, None, fx=k, fy=k, interpolation=cv.INTER_AREA)
    alpha = cv.resize(cv.extractChannel(image, 3), None, fx=k, fy=k, interpolation=cv.INTER_AREA)
    return cv.merge((gray, gray, gray, alpha)), k


def fit(reference_png_bytes, input_png_bytes):
    """Return (positive scale, left, top) from input pixels to a 1400-square view."""
    return fit_info(reference_png_bytes, input_png_bytes)["place"]


def fit_info(reference_png_bytes, input_png_bytes, force=False, *, cancel=None):
    """Match a PNG or top-down (width, height, straight RGBA bytes) FBO snapshot."""
    if cancel is not None:
        cancel()
    raw = isinstance(reference_png_bytes, tuple)
    if raw:
        w, h, pixels = reference_png_bytes
        if type(w) is not int or type(h) is not int or w != h or w < 1 or len(pixels) != w * h * 4:
            raise ValueError("기준 화면 크기와 픽셀 데이터를 확인하세요.")
    key = studio_cache.placement_key(reference_png_bytes, input_png_bytes, N)
    found = None if force else studio_cache.read_placement(key)
    if found:
        return dict(found, place=tuple(found["place"]), cached=True)
    if raw:
        ref = cv.cvtColor(np.frombuffer(pixels, np.uint8).reshape(h, w, 4), cv.COLOR_RGBA2BGRA)
    else:
        ref = _image(reference_png_bytes)
    if ref.shape[0] != ref.shape[1]:
        raise ValueError("정사각형 기준 화면이 필요합니다.")
    rx, ry, rw, rh = _bounds(ref, cancel)
    src = _image(input_png_bytes)
    sx, sy, sw, sh = _bounds(src, cancel)
    factor = N / ref.shape[1]
    scale = min(rw / sw, rh / sh)
    reference, rk = _small(ref, cancel)
    source, sk = _small(src, cancel)
    del ref, src
    m = feature_fit.match(reference, source) if reference is not None and source is not None else {}
    if cancel is not None:
        cancel()
    fallback = scale * factor, (rx - scale * sx) * factor, (ry - scale * sy) * factor
    result = dict(place=fallback, method="bounds", inliers=0, total=0)
    if m and m.get("angle") == 0 and 0.25 <= m["s"] * sk / rk / scale <= 3.5:
        p = (m["s"] * sk * factor / rk, m["x"] * factor / rk, m["y"] * factor / rk)
        if all(map(math.isfinite, p)):
            result = dict(place=p, method="sift", inliers=m["inliers"], total=m["total"])
    studio_cache.write_placement(key, result)
    return dict(result, cached=False)


def _alpha(image, encode, cancel=None):
    """Convert RGBA or BGRA in place. Valid 8-bit PMA survives a decode/encode round trip."""
    for rows in _strips(*image.shape[:2], cancel):
        strip = image[rows]
        a = strip[..., 3:].astype(np.uint16)
        rgb = strip[..., :3].astype(np.uint16)
        if encode:
            rgb = (rgb * a + 127) // 255
        else:
            rgb = (rgb * 255 + a // 2) // np.maximum(a, 1)
            rgb[a[..., 0] == 0] = 0
        strip[..., :3] = np.minimum(rgb, 255)


def _placement(s, x, y):
    if s <= 0 or not all(map(math.isfinite, (s, x, y))):
        raise ValueError("양의 배율과 올바른 위치가 필요합니다.")
    return float(s), float(x), float(y)


def _weighted(pixels):
    """Keep the full product C*A until filtering finishes, even at alpha 1."""
    values = pixels.astype(np.float32)
    values[..., :3] *= values[..., 3:]
    return values


def _straight(values):
    values[..., :3] /= np.maximum(values[..., 3:], 0.5)
    values[values[..., 3] <= 0.5] = 0
    return np.rint(values).clip(0, 255).astype(np.uint8)


def _half(image, cancel):
    """Box filter a level using exactly 2x2 samples, including odd page edges."""
    height, width = image.shape[:2]
    result = np.empty(((height + 1) // 2, (width + 1) // 2, 4), np.uint8)
    for rows in _strips(len(result), 2 * width, cancel):
        data = image[2 * rows.start:2 * rows.stop]
        if width % 2 or len(data) % 2:
            data = cv.copyMakeBorder(data, 0, len(data) % 2, 0, width % 2, cv.BORDER_REPLICATE)
        size = result.shape[1], rows.stop - rows.start
        result[rows] = _straight(cv.resize(_weighted(data), size, interpolation=cv.INTER_AREA))
    return result


def _bilinear(image, x, y):
    # Coordinates measure pixel corners. Texel (0, 0) is centered at (0.5, 0.5).
    height, width = image.shape[:2]
    x, y = np.broadcast_arrays((x - 0.5).clip(0, width - 1), (y - 0.5).clip(0, height - 1))
    ix, iy = np.floor(x).astype(np.int32), np.floor(y).astype(np.int32)
    fx, fy = (x - ix).astype(np.float32), (y - iy).astype(np.float32)
    out = np.zeros((*ix.shape, 4), np.float32)
    for j, wy in ((iy, 1 - fy), (iy + 1, fy)):
        for i, wx in ((ix, 1 - fx), (ix + 1, fx)):
            weight = wx * wy
            if weight.any():
                pixels = image[j.clip(0, height - 1), i.clip(0, width - 1)]
                out += _weighted(pixels) * weight[..., None]
    return out


class _Sampler:
    """Sample straight artwork at its native density with lazy, alpha-aware mip levels."""

    def __init__(self, source, cancel):
        self.levels = [source]
        self.limit = (max(source.shape[:2]) - 1).bit_length()
        self.cancel = cancel

    def sample(self, x, y, footprint):
        # Match GL's clamp-to-edge inside the quad. Never extend the artwork
        # into adjacent pixels outside its actual geometric footprint.
        h, w = self.levels[0].shape[:2]
        outside = (x < 0) | (x >= w) | (y < 0) | (y >= h)
        if outside.all():
            return np.zeros((*outside.shape, 4), np.uint8)
        lod = min(self.limit, math.log2(max(1.0, footprint)))
        level = int(lod)
        blend = lod - level
        if blend > 0.999:
            level, blend = level + 1, 0
        while len(self.levels) <= level + (blend > 0.001):
            self.levels.append(_half(self.levels[-1], self.cancel))
        x, y = x / (1 << level), y / (1 << level)
        if blend <= 0.001 and not outside.any():
            # An aligned texel should be copied exactly, including low alpha.
            ix, iy = np.floor(x), np.floor(y)
            if np.max(abs(x - ix - 0.5)) < 1e-7 and np.max(abs(y - iy - 0.5)) < 1e-7:
                return self.levels[level][iy.astype(np.int32), ix.astype(np.int32)]
        out = _bilinear(self.levels[level], x, y)
        if blend > 0.001:
            out *= 1 - blend
            out += _bilinear(self.levels[level + 1], x / 2, y / 2) * blend
        out[outside] = 0
        return _straight(out)


def _place(image, w, h, s, x, y, cancel=None):
    s, x, y = _placement(s, x, y)
    if s == 1 and x == y == 0 and image.shape[:2] == (h, w):
        return image.copy()
    sampler = _Sampler(image, cancel)
    out = np.empty((h, w, 4), np.uint8)
    u = (np.arange(w) + 0.5 - x) / s
    for rows in _strips(h, w, cancel):
        v = (np.arange(rows.start, rows.stop)[:, None] + 0.5 - y) / s
        out[rows] = sampler.sample(u, v, 1 / s)
    return out


def _raster(triangles, width, height, cancel=None):
    """Yield covered pixels and barycentric interpolants in bounded strips."""
    for a, b, c in triangles:
        x, y = a[:2]
        u, v = b[:2] - a[:2]
        p, q = c[:2] - a[:2]
        det = u * q - v * p
        if abs(det) < 1e-6:
            continue
        left = max(0, math.floor(min(x, b[0], c[0])))
        top = max(0, math.floor(min(y, b[1], c[1])))
        right = min(width, math.ceil(max(x, b[0], c[0])))
        bottom = min(height, math.ceil(max(y, b[1], c[1])))
        if left >= right or top >= bottom:
            continue
        dx = np.arange(left, right) + (0.5 - x)
        step = max(1, _BLOCK_PIXELS // (right - left))
        for start in range(top, bottom, step):
            if cancel is not None:
                cancel()
            dy = np.arange(start, min(start + step, bottom))[:, None] + (0.5 - y)
            l = (dx * q - dy * p) / det
            r = (dy * u - dx * v) / det
            row, col = np.nonzero((l >= -1e-8) & (r >= -1e-8) & (l + r <= 1.00000001))
            if len(row):
                l, r = l[row, col], r[row, col]
                yield (
                    row + start,
                    col + left,
                    tuple(i + l * (j - i) + r * (k - i) for i, j, k in zip(a[2:], b[2:], c[2:])),
                )


def _geometry(meshes, w, h):
    draw_order, (cx, cy, size) = meshes
    if size <= 0 or not all(map(math.isfinite, (cx, cy, size))):
        raise ValueError("카메라 범위를 확인하세요.")
    if isinstance(draw_order, dict):
        draw_order = draw_order.items()
    for name, raw in draw_order:
        data = np.frombuffer(raw, "<f4").reshape(-1, 3, 8)
        t = data[..., [0, 1, 2, 3, 7]].astype(np.float64)
        t[..., 0] = (t[..., 0] - cx) * (N / size) + N / 2
        t[..., 1] = (cy - t[..., 1]) * (N / size) + N / 2
        t[..., 2] *= w
        t[..., 3] *= h
        yield name, t


def _footprint(triangle, scale):
    """Input pixels per packed texel, from the existing Spine UV geometry."""
    dx, dy, du, dv = triangle[1] - triangle[0]
    ex, ey, eu, ev = triangle[2] - triangle[0]
    area = abs(dx * ey - dy * ex)
    if area < 1e-6:
        return 1.0
    u = math.hypot(du * ey - eu * dy, dv * ey - ev * dy)
    v = math.hypot(eu * dx - du * ex, ev * dx - dv * ex)
    return max(u, v) / area / scale


def project(
    reference_atlas_png_bytes, input_png_bytes, placement, meshes, selected=None, guard=False, pma=False,
    *, regions=(), uvs=None, touched=None, cancel=None,
):
    """Return a straight-alpha patch. meshes=(rig.mesh_order, (cx,cy,size)).
    selected is a collection of region names, or None for every visible region.
    pma describes the reference atlas, never the input or returned patch.
    A supplied touched set records names affected after overlap protection.
    """
    if cancel is not None:
        cancel()
    if isinstance(placement, dict):
        placement = tuple(placement[k] for k in ("s", "x", "y"))
    s, left, top = _placement(*placement)
    base = _image(reference_atlas_png_bytes)
    h, w = base.shape[:2]
    if guard:
        alpha = base[..., 3]
    else:
        # Without a color guard the full reference page is never needed again.
        alpha = cv.extractChannel(base, 3)
        base = None
    if cancel is not None:
        cancel()
    sampler = _Sampler(_image(input_png_bytes), cancel)
    parts = list(_geometry(meshes, w, h))
    owner = np.zeros((N, N), np.int32)
    # Every foreground attachment occludes, even when it is not selected.
    for i, (_, t) in enumerate(parts, 1):
        for y, x, (u, v, a) in _raster(t, N, N, cancel):
            u, v = u.astype(np.int32).clip(0, w - 1), v.astype(np.int32).clip(0, h - 1)
            visible = alpha[v, u] * a > 40
            owner[y[visible], x[visible]] = i
    out = np.zeros((h, w, 4), np.uint8)
    written = set()
    for i, (name, t) in enumerate(parts, 1):
        if selected is not None and name not in selected:
            continue
        for triangle in t[..., [2, 3, 0, 1]]:
            footprint = _footprint(triangle, s)
            for y, x, (u, v) in _raster((triangle,), w, h, cancel):
                inside = (u >= 0) & (v >= 0) & (u < N) & (v < N) & (alpha[y, x] > 0)
                y, x, u, v = y[inside], x[inside], u[inside], v[inside]
                # Only visibility uses the editor grid. Keep subpixel positions
                # through the inverse of the user's one scale and translation.
                visible = owner[v.astype(np.int32), u.astype(np.int32)] == i
                if not visible.any():
                    continue
                y, x = y[visible], x[visible]
                pixels = sampler.sample((u[visible] - left) / s, (v[visible] - top) / s, footprint)
                keep = pixels[:, 3] >= 25
                if guard:
                    reference = base[y, x]
                    if pma:
                        _alpha(reference.reshape(1, -1, 4), False)
                    delta = pixels[:, :3].astype(np.int16) - reference[:, :3]
                    keep &= np.abs(delta).sum(axis=1) <= 195
                out[y[keep], x[keep]] = pixels[keep]
                if keep.any():
                    written.add(name)
    del sampler, owner, base, alpha
    if regions and (selected is not None or touched is not None):
        written = _protect_patch(out, regions, selected, uvs, touched is not None, cancel)
    if cancel is not None:
        cancel()
    result = _png(out)
    if touched is not None:
        touched.update(written)
    return result


def composite(target_png, patch_png, pma=False, *, cancel=None):
    """Blend a straight-alpha patch, preserving the exact original alpha plane."""
    return _png(_blend(target_png, patch_png, pma, cancel))


def _blend(target_png, patch_png, pma, cancel, *, require_change=False):
    """Return detached pixels. Compare colors before any optional clearing."""
    if cancel is not None:
        cancel()
    target, patch = _image(target_png), _image(patch_png)
    if target.shape != patch.shape:
        raise ValueError("아틀라스 크기가 다릅니다.")
    changed = not require_change
    for rows in _strips(*target.shape[:2], cancel):
        dst, src = target[rows], patch[rows]
        mask = (src[..., 3] > 0) & (dst[..., 3] > 0)
        if not mask.any():
            continue
        if not changed:
            before = dst.copy()
        full = mask.all()
        if full and (src[..., 3] == 255).all():
            if pma:
                dst[..., :3] = (src[..., :3].astype(np.uint16) * dst[..., 3:] + 127) // 255
            else:
                dst[..., :3] = src[..., :3]
            if not changed:
                changed = not np.array_equal(before, dst)
            continue
        old = (dst.reshape(-1, 4) if full else dst[mask]).astype(np.float32)
        new = (src.reshape(-1, 4) if full else src[mask]).astype(np.float32)
        a, b = old[:, 3:] / 255, new[:, 3:] / 255
        original = old[:, :3] if pma else old[:, :3] * a
        rgb = (original * (1 - b) + new[:, :3] * b) / (b + a * (1 - b))
        colors = np.rint(rgb * a if pma else rgb).clip(0, 255)
        if full:
            dst.reshape(-1, 4)[:, :3] = colors
        else:
            dst[..., :3][mask] = colors
        if not changed:
            changed = not np.array_equal(before, dst)
    del patch, src
    if cancel is not None:
        cancel()
    if not changed:
        raise ValueError("입력 이미지를 배치해도 바뀌는 픽셀이 없습니다. 입력 그림과 위치를 확인하세요.")
    return target


def place_on_motion(rig, base, image, place, meshes, names, *, keep_unmatched=True, guard=False, cancel=None):
    """Project the working image onto the selected rig, never its donor portrait."""
    usage = rig.clip_usage(names)
    selected = {name for name, bits in usage.items() if bits & 1}
    touched = set()
    patch = project(
        base, image, place, meshes, selected=selected, guard=guard, pma=rig.pma,
        regions=rig.regions, uvs=rig.uvs, touched=touched, cancel=cancel,
    )
    if not touched:
        raise ValueError("입력 그림과 겹치는 부품이 없습니다. 겹쳐 보기에서 위치와 색 보호 설정을 확인하세요.")
    pixels = _blend(base, patch, rig.pma, cancel, require_change=True)
    cleared = set()
    if not keep_unmatched:
        exclusive = {name for name in selected if usage[name] == 1}
        cleared = clear_unmatched(pixels, rig.regions, rig.uvs, touched, exclusive, cancel=cancel)
    if cancel is not None:
        cancel()
    return _png(pixels), touched, cleared


def _parts(regions, size, cancel=None):
    """Index unique names, packed rectangles and potential polygon intersections."""
    from .edits import _box

    names, boxes, overlap, cells = {}, {}, set(), []
    for r in regions:
        name = r["name"]
        names[name] = None if name in names else r
        boxes[name] = _box(r, size)
        cells.append((name, boxes[name]))
    active = []
    for name, (x, y, right, bottom) in sorted(cells, key=lambda cell: cell[1][0]):
        if cancel is not None:
            cancel()
        active = [cell for cell in active if cell[1] > x]
        for other, _, top, end in active:
            if top < bottom and y < end:
                overlap.update((other, name))
        active.append((name, right, y, bottom))
    return names, boxes, overlap, cells


def _matches(dst, src, targets, donors):
    forward, reverse = defaultdict(set), defaultdict(set)
    for key, name in dst.refs.items():
        other = src.refs.get(key)
        if other and targets.get(name) and donors.get(other):
            forward[name].add(other)
            reverse[other].add(name)
    for name, target in targets.items():
        if not target:
            continue
        if donors.get(name):
            yield target, donors[name]
        elif name not in donors and len(forward[name]) == 1:
            (other,) = forward[name]
            if other not in targets and len(reverse[other]) == 1:
                yield target, donors[other]


def _coverage(name, box, size, uvs, cancel=None):
    """Exact texel centers covered by a mesh, or None for a rectangular attachment."""
    if not uvs or name not in uvs:
        return None
    x, y, right, bottom = box
    uv = np.frombuffer(uvs[name], "<f4").reshape(-1, 3, 2)
    if not len(uv) or not np.isfinite(uv).all():
        raise ValueError("부품의 UV 좌표를 확인하세요.")
    triangles = uv * size - [x, y]
    mask = np.zeros((bottom - y, right - x), bool)
    for row, col, _ in _raster(triangles, right - x, bottom - y, cancel):
        mask[row, col] = True
    return mask


def replacement_mask(region, box, size, regions, uvs, cancel=None):
    """Restrict edits to this mesh, reserving its neighbors and ambiguous aliases."""
    from .edits import _box

    name = region.get("name")
    writable = _coverage(name, box, size, uvs, cancel)
    x, y, right, bottom = box
    skipped_target = False
    counts = defaultdict(int)
    regions = tuple(regions)
    for other in regions:
        counts[other["name"]] += 1
    for other in regions:
        if not skipped_target and other == region:
            skipped_target = True
            continue
        a, b, c, d = _box(other, size)
        a, b, c, d = max(a, x), max(b, y), min(c, right), min(d, bottom)
        if a >= c or b >= d:
            continue
        if writable is None:
            writable = np.ones((bottom - y, right - x), bool)
        peer = other["name"]
        blocked = _coverage(peer, (a, b, c, d), size, uvs, cancel) if counts[peer] == 1 else None
        area = writable[b - y:d - y, a - x:c - x]
        if blocked is None:
            area.fill(False)
        else:
            area &= ~blocked
    if writable is not None and not writable.any():
        raise ValueError("다른 부품과 공유하는 영역을 제외하면 교체할 픽셀이 없습니다.")
    return writable


def _protect_patch(out, regions, selected, uvs, report, cancel):
    size = out.shape[1], out.shape[0]
    names, _, overlap, cells = _parts(regions, size, cancel)
    if selected is not None:
        for name, box in cells:
            if name in selected:
                continue
            if cancel is not None:
                cancel()
            x, y, right, bottom = box
            view = out[y:bottom, x:right]
            if not view[..., 3].any():
                continue
            blocked = _coverage(name, box, size, uvs, cancel) if names[name] else None
            if blocked is None:
                view.fill(0)
            else:
                view[blocked] = 0
    touched = set()
    if report:
        for name, box in cells:
            if name in touched or (selected is not None and name not in selected):
                continue
            if cancel is not None:
                cancel()
            x, y, right, bottom = box
            alpha = out[y:bottom, x:right, 3]
            if alpha.any():
                mask = _coverage(name, box, size, uvs, cancel) if name in overlap else None
                if mask is None or np.any(alpha, where=mask):
                    touched.add(name)
    return touched


def _mask(rig, name, box, overlap, cancel):
    if name in overlap:
        return _coverage(name, box, (rig.width, rig.height), rig.uvs, cancel)
    return None


def _page(rig, files):
    raw = files.get(rig.page)
    if not raw:
        pages = [data for path, data in files.items() if path.lower().endswith(".png")]
        if len(pages) != 1:
            raise ValueError("아틀라스 PNG 파일을 확인하세요.")
        raw = pages[0]
    page = _image(raw)
    if page.shape[:2] != (rig.height, rig.width):
        raise ValueError("아틀라스 크기가 다릅니다.")
    return page


def _reserved_cells(size, cells, overlap, writable, unique, uvs, cancel):
    """Protect the actual texels of neighboring meshes and entire ambiguous cells."""
    reserved = None
    for name, box in cells:
        if name in writable or name not in overlap:
            continue
        if cancel is not None:
            cancel()
        if reserved is None:
            reserved = np.zeros((size[1], size[0]), bool)
        x, y, right, bottom = box
        mask = _coverage(name, box, size, uvs, cancel) if name in unique else None
        reserved[y:bottom, x:right] |= True if mask is None else mask
    return reserved


def clear_unmatched(image, regions, uvs, matched, eligible, *, cancel=None):
    """Clear unmatched cells on a detached BGRA page and return the cleared names.

    Duplicate names and aliases of the same packed rectangle are never cleared.
    A real match is required so an empty projection cannot erase the whole page.
    """
    if cancel is not None:
        cancel()
    if not matched:
        return set()
    size = image.shape[1], image.shape[0]
    names, _, overlap, cells = _parts(regions, size, cancel)
    if names.keys().isdisjoint(matched):
        return set()
    counts = defaultdict(int)
    for _, box in cells:
        counts[box] += 1
    unique = {name for name, box in cells if names[name] and counts[box] == 1}
    missing = (unique & eligible) - matched
    if not missing:
        return set()
    reserved = _reserved_cells(size, cells, overlap, missing, unique, uvs, cancel)
    cleared = set()
    for name, box in cells:
        if name not in missing:
            continue
        if cancel is not None:
            cancel()
        x, y, right, bottom = box
        area = image[y:bottom, x:right]
        mask = _coverage(name, box, size, uvs, cancel)
        if reserved is not None and name in overlap:
            blocked = reserved[y:bottom, x:right]
            if blocked.any():
                mask = ~blocked if mask is None else mask & ~blocked
        if mask is None:
            if not area.any():
                continue
            area.fill(0)
        elif np.any(area, where=mask[..., None]):
            np.copyto(area, 0, where=mask[..., None])
        else:
            continue
        cleared.add(name)
    return cleared


def transplant(target_files, donor_files, scope=7, *, keep_unmatched=True, cancel=None):
    """Transfer unique named or one-to-one slot matches into a new target PNG.

    Call once per atlas. Use 1 for battle-only cells, 2 for evolution-only
    cells, 3 for both, 4 for the separate VS atlas, or 7 for the entire atlas.
    A partial transfer preserves shared cells and any intersecting their bounds.
    Set keep_unmatched=False to clear safe, unmatched cells in the same scope.
    """
    from .rig import Rig

    if scope not in range(1, 8):
        raise ValueError("이식 범위를 선택하세요.")
    if cancel is not None:
        cancel()
    dst, src = Rig(target_files), Rig(donor_files)
    if cancel is not None:
        cancel()
    out, source = _page(dst, target_files), _page(src, donor_files)
    targets, boxes, overlaps, cells = _parts(dst.regions, (dst.width, dst.height), cancel)
    donors, origins, adjacent, _ = _parts(src.regions, (src.width, src.height), cancel)
    bit = scope & 3
    protected = [box for n, box in cells if bit in (1, 2) and dst.usage.get(n) != bit]

    def in_scope(box):
        x, y, right, bottom = box
        return not any(a < right and x < c and b < bottom and y < e for a, b, c, e in protected)

    matches = list(_matches(dst, src, targets, donors))
    mapped = {r["name"] for r, _ in matches}
    # A missing donor must never erase a neighboring or aliased target.
    # Preserve actual UV coverage, falling back to the rectangle for quads
    # and duplicate names whose individual meshes cannot be distinguished.
    reserved = _reserved_cells(
        (dst.width, dst.height), cells, overlaps, mapped,
        {n for n, r in targets.items() if r}, dst.uvs if overlaps else None, cancel,
    )
    written = set()
    for r, d in matches:
        if cancel is not None:
            cancel()
        box = boxes[r["name"]]
        x, y, right, bottom = box
        if box in written or not in_scope(box):
            continue
        # Only unpack/repack existing Spine storage orientations.
        origin = origins[d["name"]]
        a, b, c, e = origin
        cell = source[b:e, a:c]
        mask = _mask(src, d["name"], origin, adjacent, cancel)
        resized = (r["width"], r["height"]) != (d["width"], d["height"])
        if mask is not None or (resized and src.pma) or (not resized and src.pma != dst.pma):
            cell = cell.copy()
        if mask is not None:
            cell[~mask] = 0
        cell = np.rot90(cell, -d.get("degrees", 0) // 90)
        w, h = r["width"], r["height"]
        if cell.shape[:2] != (h, w):
            if src.pma:
                _alpha(cell, False, cancel)
            s = min(w / d["width"], h / d["height"])
            cell = _place(cell, w, h, s, (w - d["width"] * s) / 2, (h - d["height"] * s) / 2, cancel)
            if dst.pma:
                _alpha(cell, True, cancel)
        elif src.pma != dst.pma:
            _alpha(cell, dst.pma, cancel)
        packed = np.rot90(cell, r.get("degrees", 0) // 90)
        mask = _mask(dst, r["name"], box, overlaps, cancel)
        blocked = reserved[y:bottom, x:right] if reserved is not None else None
        if blocked is not None and blocked.any():
            mask = ~blocked if mask is None else mask & ~blocked
        if mask is None:
            out[y:bottom, x:right] = packed
        else:
            if not mask.any():
                continue
            np.copyto(out[y:bottom, x:right], packed, where=mask[..., None])
        written.add(box)
    if not written:
        raise ValueError("선택한 장면에 따로 이식할 수 있는 공통 부품이 없습니다.")
    del source, reserved, cell, packed, blocked, mask
    if not keep_unmatched:
        # An ambiguous donor name is not evidence that a part is missing.
        eligible = {n for n, box in cells if n not in donors and in_scope(box)}
        if eligible:
            clear_unmatched(out, dst.regions, dst.uvs, mapped, eligible, cancel=cancel)
    if cancel is not None:
        cancel()
    return _png(out)
