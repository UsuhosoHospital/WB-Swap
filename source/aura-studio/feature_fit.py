"""Optional in-memory feature registration. Coordinates refer to PNG pixels."""
import math
import struct
import threading
from functools import lru_cache

_init_lock = threading.Lock()
_LIMIT = 768


@lru_cache(maxsize=1)
def _libraries():
    try:
        import cv2 as cv
        import numpy as np
        cv.setNumThreads(1)
        if not hasattr(cv, 'SIFT_create'):
            return None
        return cv, np
    except Exception:
        return None


def _features(raw, detector, cv, np):
    if isinstance(raw, np.ndarray):
        # Native callers already have a bounded OpenCV image. Treat it as read-only.
        if raw.dtype != np.uint8 or raw.ndim not in (2, 3):
            return None
        image = raw
        h, w = image.shape[:2]
    else:
        if len(raw) > 16_000_000 or raw[:16] != b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR':
            return None
        w, h = struct.unpack('>II', raw[16:24])
        if raw[24] != 8:
            return None
        image = None
    if min(w, h) < 20 or max(w, h) > 2048:
        return None
    if image is None:
        image = cv.imdecode(np.frombuffer(raw, np.uint8), cv.IMREAD_UNCHANGED)
        if image is None:
            return None
    gray = image if image.ndim == 2 else cv.cvtColor(image, cv.COLOR_BGR2GRAY)
    mask = None
    if image.ndim == 3 and image.shape[2] == 4:
        alpha = image[:, :, 3]
        mask = (alpha > 80).astype(np.uint8)
        # Hidden texture colors must not contribute descriptors along the outline.
        gray[alpha < 64] = 0
    scale = min(1., _LIMIT / max(w, h))
    if scale < 1:
        size = round(w * scale), round(h * scale)
        gray = cv.resize(gray, size, interpolation=cv.INTER_AREA)
        if mask is not None:
            mask = cv.resize(mask, size, interpolation=cv.INTER_NEAREST)
    keys, desc = detector.detectAndCompute(gray, mask)
    if desc is None or len(keys) < 10:
        return None
    xy = np.float32([k.pt for k in keys])
    xy *= [w / gray.shape[1], h / gray.shape[0]]
    return xy, desc, scale


def _fixed_axes(source, target, sk, rk, np):
    # Every candidate maps (x,y) to (s*x+dx, s*y+dy) with the same positive s.
    n = len(source)
    if n < 10:
        return None
    if n <= 40:
        i, j = np.triu_indices(n, 1)
    else:
        i, j = np.random.default_rng(1224).integers(n, size=(2, 768))
    ds, dt = source[i] - source[j], target[i] - target[j]
    lengths = (ds * ds).sum(axis=1)
    scales = (ds * dt).sum(axis=1) / np.maximum(lengths, 1e-9)
    good = (lengths * sk**2 >= 12**2) & (scales >= .08) & (scales <= 12.)
    scales = scales[good, None]
    i, j = i[good], j[good]
    offsets = (target[i] + target[j] - scales * (source[i] + source[j])) / 2
    limit = (3.5 / rk) ** 2
    best, mask = 0, None
    for start in range(0, len(scales), 64):
        block = slice(start, start + 64)
        err = scales[block, None] * source + offsets[block, None] - target
        distances = (err * err).sum(axis=2)
        scores = np.maximum(0., limit - distances).sum(axis=1)
        idx = scores.argmax()
        if scores[idx] > best:
            best = scores[idx]
            mask = distances[idx] <= limit
    if mask is None:
        return None
    for _ in range(5):
        if mask.sum() < max(10, n * .15):
            return None
        x, y = source[mask], target[mask]
        a, b = x.mean(axis=0), y.mean(axis=0)
        spread = ((x - a)**2).sum()
        if spread <= 1e-9:
            return None
        scale = float(((x - a) * (y - b)).sum() / spread)
        if not .08 <= scale <= 12:
            return None
        offset = b - scale * a
        refined = ((scale * source + offset - target)**2).sum(axis=1) <= limit
        if np.array_equal(mask, refined):
            break
        mask = refined
    return scale, offset, mask


def _estimate(ref, src, cv, np):
    rp, rd, rk = ref
    sp, sd, sk = src
    matcher = cv.BFMatcher(cv.NORM_L2)
    pairs = matcher.knnMatch(sd, rd, k=2)
    reverse = {m.queryIdx: m.trainIdx for m in matcher.match(rd, sd)}
    good = [a for a, b in pairs if a.distance < .78 * b.distance and reverse.get(a.trainIdx) == a.queryIdx]
    # SIFT can assign multiple orientations to one location. Count that anchor once.
    seen_src, seen_ref, keep = set(), set(), []
    for m in sorted(good, key=lambda x: x.distance):
        a = tuple(np.rint(sp[m.queryIdx] * (sk / 2)))
        b = tuple(np.rint(rp[m.trainIdx] * (rk / 2)))
        if a in seen_src or b in seen_ref:
            continue
        seen_src.add(a)
        seen_ref.add(b)
        keep.append(m)
    if len(keep) < 10:
        return {}
    source = sp[[m.queryIdx for m in keep]]
    target = rp[[m.trainIdx for m in keep]]
    fit = _fixed_axes(source, target, sk, rk, np)
    if fit is None:
        return {}
    scale, offset, ok = fit
    count = int(ok.sum())
    if count < max(10, len(keep) * .15):
        return {}
    # Reject tiny, coincident or almost collinear support on either side.
    for points, factor in [(source[ok], sk), (target[ok], rk)]:
        axes = np.linalg.svd((points - points.mean(axis=0)) * factor, compute_uv=False) / math.sqrt(count)
        if axes[0] < 15 or axes[1] < 5:
            return {}
    return dict(s=scale, angle=0., x=float(offset[0]), y=float(offset[1]),
                points=np.column_stack((target, source)).tolist(), mask=ok.tolist(),
                inliers=count, total=len(keep))


def match(reference_png_bytes, source_png_bytes):
    """Estimate a uniform mapping from PNGs or read-only gray/BGR/BGRA arrays."""
    # Only initialization touches OpenCV's global thread settings.
    # Detectors and matchers belong to one request; studio bounds concurrency.
    with _init_lock:
        libs = _libraries()
    if not libs:
        return {}
    cv, np = libs
    try:
        detector = cv.SIFT_create(nfeatures=1800)
        ref = _features(reference_png_bytes, detector, cv, np)
        if not ref:
            return {}
        src = _features(source_png_bytes, detector, cv, np)
        return _estimate(ref, src, cv, np) if src else {}
    except (cv.error, ValueError, TypeError, IndexError, struct.error, np.linalg.LinAlgError):
        return {}
