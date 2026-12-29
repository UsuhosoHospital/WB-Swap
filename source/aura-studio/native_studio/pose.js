"use strict";

// One QuickJS context per Rig. Spine core only needs the atlas metadata.
const S = spine;
const quad = [0, 1, 2, 2, 3, 0];
let data, atlas, rig, cameraRig, clips, lastClip, lastTime;
const clipper = new S.SkeletonClipping();
let points = new Float32Array(1024);
let output = new Float32Array(32768);
let spans;

// Match studio.js: even an image-free skin can enable bones and constraints.
function makeSkeleton(data) {
    const rig = new S.Skeleton(data);
    const variants = data.skins.filter(s => s !== data.defaultSkin);
    const locale = name => variants.find(s => s.name.toUpperCase() === name);
    let chosen = locale("JP") || locale("JA");
    if (!chosen && variants.length === 1) chosen = variants[0];
    if (!chosen && variants.length > 1) {
        const missing = [];
        function check(index, name) {
            if (name && !data.defaultSkin?.getAttachment(index, name)) missing.push([index, name]);
        }
        for (const slot of data.slots) check(slot.index, slot.attachmentName);
        for (const clip of data.animations) for (const track of clip.timelines)
            if (track.attachmentNames) for (const name of track.attachmentNames) check(track.slotIndex, name);
        const complete = variants.filter(s => missing.every(([i, name]) => s.getAttachment(i, name)));
        if (complete.length === 1) chosen = complete[0];
        else if (!missing.length) {
            const structural = variants.filter(s => s.bones.length || s.constraints.length);
            if (structural.length === 1) chosen = structural[0];
        }
    }
    if (chosen) rig.setSkin(chosen);
    rig.setToSetupPose();
    return rig;
}

// As in part-place.js, use all attachment keys. Sampling frames misses brief poses.
function partInfo(selected) {
    const slots = data.slots.map(() => new Map());
    for (const clip of data.animations) {
        const bit = selected ? (selected.has(clip.name) ? 1 : 2) : (/excite/i.test(clip.name) ? 2 : 1);
        const tracks = new Map(clip.timelines.filter(t => t.attachmentNames).map(t => [t.slotIndex, t]));
        for (const slot of data.slots) {
            const track = tracks.get(slot.index), keys = slots[slot.index];
            const add = name => { if (name) keys.set(name, (keys.get(name) || 0) | bit); };
            if (!track || track.frames[0] > 0) add(slot.attachmentName);
            if (track) for (const name of track.attachmentNames) add(name);
        }
    }
    const usage = Object.create(null), refs = [];
    for (const skin of data.skins) for (const {slotIndex, name, attachment: a} of skin.getAttachments()) {
        if (a.region) refs.push([skin.name, data.slots[slotIndex].name, name, a.region.name]);
        const bit = slots[slotIndex].get(name);
        if (bit) for (const r of a.sequence?.regions || [a.region])
            if (r) usage[r.name] = (usage[r.name] || 0) | bit;
    }
    return {usage, refs};
}

// Compute the exact scopes only when editing, not during background preload.
// 1 = selected only, 2 = other clips only, 3 = shared atlas region.
function clipParts(names) {
    return JSON.stringify(partInfo(new Set(JSON.parse(names))).usage);
}

function meshUVs() {
    const groups = new Map(), quads = new Set();
    for (const skin of data.skins) for (const {attachment: a} of skin.getAttachments()) {
        if (!a.region) continue;
        const name = a.region.name;
        if (!a.triangles?.length) quads.add(name);
        else {
            if (!groups.has(name)) groups.set(name, new Set());
            groups.get(name).add(a);
        }
    }
    const result = Object.create(null);
    for (const [name, meshes] of groups) {
        if (quads.has(name)) continue;
        let size = 0;
        for (const m of meshes) size += m.triangles.length * 2;
        const uv = new Float32Array(size);
        let j = 0;
        for (const m of meshes) for (const i of m.triangles) {
            uv[j++] = m.uvs[i * 2];
            uv[j++] = m.uvs[i * 2 + 1];
        }
        result[name] = new Uint8Array(uv.buffer).toBase64();
    }
    return JSON.stringify(result);
}

function loadRig(atlasText, skeleton) {
    atlas = new S.TextureAtlas(atlasText);
    if (atlas.pages.length !== 1) throw Error("아틀라스 페이지가 하나인 모션을 선택하세요.");
    const {name: page, width, height, pma} = atlas.pages[0];
    if (!(width > 0 && height > 0 && width <= 8192 && height <= 8192))
        throw Error("아틀라스 크기를 확인하세요.");
    if (!atlas.regions.length) throw Error("배치표에 부품이 없습니다.");
    for (const r of atlas.regions) {
        const swapped = r.degrees === 90 || r.degrees === 270;
        const w = swapped ? r.height : r.width, h = swapped ? r.width : r.height;
        if (![0, 90, 180, 270].includes(r.degrees) || ![r.x, r.y, w, h].every(Number.isSafeInteger) ||
            w <= 0 || h <= 0 || r.x < 0 || r.y < 0 || r.x + w > width || r.y + h > height)
            throw Error("배치표의 부품 위치와 방향을 확인하세요 · " + r.name);
    }
    data = new S.SkeletonBinary(new S.AtlasAttachmentLoader(atlas)).readSkeletonData(Uint8Array.fromBase64(skeleton));
    clips = new Map(data.animations.map(a => [a.name, a]));
    rig = makeSkeleton(data);
    return JSON.stringify({
        page, width, height, pma: !!pma, skin: rig.skin?.name || "default",
        physics: rig.physicsConstraints.length, darkSlots: data.slots.filter(s=>s.darkColor).length,
        clips: data.animations.map(({name, duration}) => ({name, duration})),
        regions: atlas.regions.map(({name, x, y, width, height, degrees}) => ({name, x, y, width, height, degrees})),
        ...partInfo()
    });
}

function pose(target, clip, time, dt, previous = -1) {
    if (dt == null) {
        target.time = 0;
        for (const constraint of target.physicsConstraints) constraint.reset();
    } else if (dt > 0) target.update(dt);
    target.setToSetupPose();
    clip.apply(target, previous, time, false, [], 1, S.MixBlend.replace, S.MixDirection.mixIn);
    target.updateWorldTransform(S.Physics.update);
}

function bounds(name) {
    // A separate skeleton keeps camera queries from changing playback physics.
    if (!cameraRig) cameraRig = makeSkeleton(data);
    const idle = /excite/i.test(name) &&
        (data.animations.find(a => /^00_idle$/i.test(a.name)) ||
         data.animations.find(a => /^(?:[0-9]+_)?idle(?:_|$)/i.test(a.name)));
    for (const clip of [idle, clips.get(name)]) {
        if (!clip) continue;
        pose(cameraRig, clip, 0, null);
        const b = cameraRig.getBoundsRect();
        const size = Math.max(b.width, b.height) * 1.09 * (clip === idle ? 1.22 : 1);
        if (size > 0 && Number.isFinite(b.x + b.y + size))
            return JSON.stringify([b.x + b.width / 2, b.y + b.height / 2, size]);
    }
    const size = data.width || 1500;
    return JSON.stringify([data.x + size / 2, data.y + (data.height || size) / 2, size]);
}

function draw(slot, a, offset) {
    const c = rig.color, s = slot.color, t = a.color;
    const alpha = c.a * s.a * t.a;
    if (alpha <= 0) return offset;
    const n = a.worldVerticesLength || 8;
    if (points.length < n) points = new Float32Array(n);
    if (a instanceof S.RegionAttachment) a.computeWorldVertices(slot, points, 0, 2);
    else a.computeWorldVertices(slot, 0, n, points, 0, 2);
    let xy = points, uv = a.uvs, indices = a.triangles || quad;
    if (clipper.isClipping()) {
        clipper.clipTrianglesUnpacked(xy, indices, indices.length, uv);
        xy = clipper.clippedVertices;
        uv = clipper.clippedUVs;
        indices = clipper.clippedTriangles;
    }
    if (!indices.length) return offset;
    const end = offset + indices.length * 8;
    if (end > output.length) {
        const larger = new Float32Array(Math.max(output.length * 2, end));
        larger.set(output);
        output = larger;
    }
    const dst = output, red = c.r * s.r * t.r * alpha, green = c.g * s.g * t.g * alpha, blue = c.b * s.b * t.b * alpha;
    for (let i = 0; i < indices.length; i++) {
        const p = indices[i] * 2;
        dst[offset++] = xy[p];
        dst[offset++] = xy[p + 1];
        dst[offset++] = uv[p];
        dst[offset++] = uv[p + 1];
        dst[offset++] = red;
        dst[offset++] = green;
        dst[offset++] = blue;
        dst[offset++] = alpha;
    }
    const dark=slot.darkColor;
    const span=[a.region.name, slot.data.blendMode, end * 4];
    if(dark) span.push([dark.r * alpha, dark.g * alpha, dark.b * alpha]);
    spans.push(span);
    return end;
}

function frame(name, time, elapsed = null) {
    const clip = clips.get(name);
    // An explicit playback step survives wrapping. Seeks, clip changes and
    // reset are discontinuities and must not integrate a many-second jump.
    const dt = clip === lastClip && elapsed != null && elapsed >= 0 ? elapsed : null;
    pose(rig, clip, time, dt, dt == null ? -1 : lastTime);
    lastClip = clip;
    lastTime = time;
    let offset = 0;
    spans = [];
    for (const slot of rig.drawOrder) {
        const a = slot.attachment;
        if (slot.bone.active) {
            if (a instanceof S.ClippingAttachment) {
                clipper.clipStart(slot, a);
                continue;
            }
            if (a instanceof S.MeshAttachment || a instanceof S.RegionAttachment)
                offset = draw(slot, a, offset);
        }
        clipper.clipEndWithSlot(slot);
    }
    clipper.clipEnd();
    return new Uint8Array(output.buffer, 0, offset * 4).toBase64();
}

function frameSpans() { return JSON.stringify(spans); }
