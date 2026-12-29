"""Synthetic Spine 4.2 transfers through the production QuickJS bridge and reader."""

import base64
import json
import struct
import unittest

import native_app  # noqa: F401 - use the desktop app's local dependency paths
from native_studio import motion


def uint(value):
    out = bytearray()
    while value > 127:
        out.append(128 | (value & 127))
        value >>= 7
    out.append(value)
    return bytes(out)


def string(text):
    raw = text.encode()
    return uint(len(raw) + 1) + raw


def floats(*values):
    return struct.pack(f">{len(values)}f", *values)


def curve(kind, *channels, slot=False, duration=2):
    """Four keys with distinct per-channel Bezier handles, a step and a linear segment."""
    out = bytearray((kind, 4, len(channels)))
    for i, (time, offset) in enumerate(((0, 0), (.25, 6), (.5, 2), (1, 10))):
        out += floats(time * duration)
        values = [v + offset for v in channels]
        out += bytes(values) if slot else floats(*values)
        if i == 1:
            out.append(2)
            for value in channels:
                unit = 255 if slot else 1
                # Both axes differ between handles. Only the time axis should be retimed.
                out += floats((1 + value % 4) * duration / 32, (value + 5) / unit,
                              (5 + value % 3) * duration / 32, (value + 1) / unit)
        elif i:
            out.append(1 if i == 2 else 0)
    return bytes(out)


def color(kind, *channels, duration=2):
    return curve(kind, *channels, slot=True, duration=duration)


def attachment(ref, duration=2):
    return b"\x00\x02" + floats(0) + uint(0) + floats(duration) + uint(ref)


def animation(name, slots, bones, draw_time=.125):
    def group(tracks):
        return b"\x01\x00" + uint(len(tracks)) + b"".join(tracks) if tracks else b"\x00"

    # A harmless draw-order key distinguishes the retained destination tail.
    tail = bytes(5) + uint(1) + floats(draw_time) + uint(0) + uint(0)
    return string(name) + uint(len(slots) + len(bones) + 1) + group(slots) + group(bones) + tail


def fixture(*, bones=(), slots=(), width=64, dark=False, blend=0, sprite="chip", padding=0):
    """An actual tiny binary rig. A different width selects cross-rig adaptation."""
    names = [f"unused-{i}" for i in range(padding)] + [sprite]
    ref = uint(len(names))
    data = bytes(8) + string("4.2.121") + floats(0, 0, width, 64, 100) + uint(0)
    data += uint(len(names)) + b"".join(map(string, names))
    data += uint(1) + string("root") + floats(0, 0, 0, 1, 1, 0, 0, 2) + bytes(2)
    data += uint(1) + string("face") + uint(0) + b"\xff" * 4
    data += (bytes(4) if dark else b"\xff" * 4) + ref + uint(blend)
    data += bytes(4)  # No IK, transform, path or physics constraints.
    data += b"\x01\x00\x01" + ref + uint(0) + floats(0, 0, 1, 1, 2, 2)
    data += bytes(2) + uint(2)  # No alternate skins or events, two animations.
    data += animation("move", slots, bones, draw_time=.125 if width == 64 else .0625)
    data += animation("untouched", (), (curve(2, 73 if width == 64 else 80),))
    atlas = f"sheet.png\nsize:2,2\n{sprite}\nbounds:0,0,2,2\n".encode()
    return {"test.skel": data, "test.atlas": atlas, "other": b"keep"}


def sample(files, times):
    """Observe the actual Spine runtime independently of the binary editing code."""
    ctx = motion.quickjs.Context()
    ctx.eval(motion._sources()[0])
    ctx.eval("""
    function readSamples(atlas, bytes, times) {
        const s = spine;
        const loader = new s.AtlasAttachmentLoader(new s.TextureAtlas(atlas));
        const data = new s.SkeletonBinary(loader).readSkeletonData(Uint8Array.fromBase64(bytes));
        const skeleton = new s.Skeleton(data);
        return JSON.stringify(JSON.parse(times).map(t => {
            skeleton.setToSetupPose();
            data.animations[0].apply(skeleton, -1, t, false, [], 1, s.MixBlend.replace, s.MixDirection.mixIn);
            const {x,y} = skeleton.bones[0], {r,g,b,a} = skeleton.slots[0].color;
            return [x,y,r,g,b,a];
        }));
    }
    """)
    return json.loads(ctx.get("readSamples")(
        files["test.atlas"].decode(), base64.b64encode(files["test.skel"]).decode(), json.dumps(times)
    ))


class MotionChannels(unittest.TestCase):
    def merge(self, target, donor, expected):
        before = target.copy(), donor.copy()
        result = motion.transfer_clips(target, {"move": donor})
        self.assertEqual((target, donor), before)
        # Check the whole output including track counts, time handles, the
        # destination skeleton, all unrelated timelines and the second clip.
        self.assertEqual(result["files"], expected)
        change, = result["changes"]
        self.assertEqual(change["name"], "move")
        self.assertGreaterEqual(change["samples"], 3)
        return result["files"], change

    def test_retimed_x_and_alpha_preserve_y_and_rgb_cubic_curves(self):
        target = fixture(bones=(curve(1, 10, 21),), slots=(color(1, 41, 82, 123, 140),))
        donor = fixture(width=65, bones=(curve(2, 92, duration=1),), slots=(color(5, 181, duration=1),))
        expected = fixture(bones=(curve(2, 92), curve(3, 21)),
                           slots=(color(5, 181), color(2, 41, 82, 123)))
        output, info = self.merge(target, donor, expected)
        self.assertTrue(info["retimed"])
        self.assertEqual((info["ratio"], info["before"], info["donor"], info["after"]), (2, 2, 1, 2))
        times = (0, .06, .22, .4, .5, .7, 1, 1.73, 2)
        old = sample(target, times)
        new = sample(donor, [t / 2 for t in times])
        for actual, dst, src in zip(sample(output, times), old, new, strict=True):
            for value, want in zip(actual, [src[0], *dst[1:5], src[5]], strict=True):
                self.assertAlmostEqual(value, want, places=5)

    def test_y_and_rgb_leave_prior_x_and_alpha(self):
        old = fixture(bones=(curve(1, 11, 21),), slots=(color(1, 31, 41, 51, 61),))
        src = fixture(width=66, bones=(curve(3, 110),), slots=(color(2, 151, 162, 173),))
        expected = fixture(bones=(curve(3, 110), curve(2, 11)),
                           slots=(color(2, 151, 162, 173), color(5, 61)))
        _, info = self.merge(old, src, expected)
        self.assertFalse(info["retimed"])
        self.assertEqual(info["skipped"], 0)

    def test_full_tracks_replace_both_split_channels_without_duplicates(self):
        old = fixture(bones=(curve(2, 10), curve(3, 20), curve(0, 13)),
                      slots=(color(2, 41, 52, 63), color(5, 77)))
        src = fixture(width=66, bones=(curve(1, 100, 90),), slots=(color(1, 20, 30, 40, 50),))
        expected = fixture(bones=(curve(1, 100, 90), curve(0, 13)), slots=(color(1, 20, 30, 40, 50),))
        _, info = self.merge(old, src, expected)
        self.assertEqual((info["bones"], info["slots"], info["skipped"]), (1, 1, 0))

    def test_scale_and_shear_keep_the_untouched_coordinate(self):
        for base in (4, 7):
            with self.subTest(base=base):
                self.merge(fixture(bones=(curve(base, 2, 3),)),
                           fixture(width=70, bones=(curve(base + 1, 6),)),
                           fixture(bones=(curve(base + 1, 6), curve(base + 2, 3))))

    def test_alpha_only_preserves_both_tints(self):
        old = fixture(dark=True, slots=(color(3, 10, 21, 32, 43, 54, 65, 76),))
        src = fixture(width=70, slots=(color(5, 119),))
        expected = fixture(dark=True, slots=(color(5, 119), color(4, 10, 21, 32, 54, 65, 76)))
        self.merge(old, src, expected)

    def test_compatible_two_tint_donor_leaves_existing_alpha(self):
        old = fixture(dark=True, slots=(color(3, 10, 21, 32, 43, 54, 65, 76),))
        rgb2 = color(4, 78, 67, 56, 45, 34, 23)
        src = fixture(width=70, dark=True, slots=(rgb2,))
        expected = fixture(dark=True, slots=(rgb2, color(5, 43)))
        self.merge(old, src, expected)

    def test_identical_structure_still_uses_the_entire_donor_clip(self):
        old = fixture(bones=(curve(1, 18, 34),), slots=(color(2, 12, 22, 32),))
        src = fixture(bones=(curve(2, 120, duration=1),))
        _, info = self.merge(old, src, src)
        self.assertTrue(info["whole"])
        self.assertEqual((info["before"], info["after"]), (2, 1))

    def test_unrepresentable_dark_only_remainder_is_skipped(self):
        old_color = color(3, 11, 22, 33, 44, 55, 66, 77)
        old = fixture(dark=True, slots=(old_color,))
        src = fixture(width=66, slots=(color(2, 55, 77, 99),), bones=(curve(2, 19),))
        expected = fixture(dark=True, slots=(old_color,), bones=(curve(2, 19),))
        _, info = self.merge(old, src, expected)
        self.assertEqual(info["slots"], 0)
        self.assertEqual(info["kept"], [{"name": "face", "why": "기존 이중 색조 보존"}])

    def test_dark_only_collision_does_not_discard_a_compatible_attachment(self):
        # A dark-only timeline cannot be serialized. The sprite switch in
        # this same slot remains compatible and independent of color.
        original = color(3, 11, 22, 33, 44, 55, 66, 77)
        old = fixture(dark=True, slots=(original,))
        src = fixture(width=66, slots=(attachment(1), color(2, 55, 77, 99)), bones=(curve(2, 19),))
        expected = fixture(dark=True, slots=(attachment(1), original), bones=(curve(2, 19),))
        _, info = self.merge(old, src, expected)
        self.assertEqual((info["bones"], info["slots"], info["skipped"]), (1, 1, 1))
        self.assertEqual(info["kept"], [{"name": "face", "why": "기존 이중 색조 보존"}])

    def test_duplicate_donor_channel_is_rejected_without_last_writer_wins(self):
        old = fixture(bones=(curve(1, 22, 33),), slots=(color(1, 31, 41, 51, 61),))
        for name, donor in (
            ("X", fixture(width=69, bones=(curve(1, 101, 102), curve(2, 91)))),
            ("alpha", fixture(width=69, slots=(color(5, 70), color(1, 20, 30, 40, 50)))),
        ):
            with self.subTest(channel=name):
                before = old.copy(), donor.copy()
                with self.assertRaisesRegex(ValueError, "중복|같은 채널|겹치는 채널"):
                    motion.transfer_clips(old, {"move": donor})
                self.assertEqual((old, donor), before)

    def test_nonfinite_alpha_bezier_is_rejected_even_when_bone_pose_is_finite(self):
        bad = bytearray(color(5, 120))
        # Three header bytes, two (time, alpha) pairs, curve mode, first handle time.
        first_control_value = 3 + 2 * (4 + 1) + 1 + 4
        struct.pack_into(">f", bad, first_control_value, float("nan"))
        old = fixture(slots=(color(1, 33, 44, 55, 66),))
        donor = fixture(width=69, slots=(bytes(bad),))
        before = old.copy(), donor.copy()
        with self.assertRaises(ValueError):
            motion.transfer_clips(old, {"move": donor})
        self.assertEqual((old, donor), before)

    def test_unsupported_dark_tint_and_blend_mismatch_never_replace_destination(self):
        original = color(1, 12, 24, 36, 48)
        old = fixture(slots=(original,))
        bone = curve(2, 99)
        expected = fixture(slots=(original,), bones=(bone,))
        for options, why in (
            (dict(dark=True, slots=(color(3, 1, 2, 3, 4, 5, 6, 7),)), "이중 색조 미지원"),
            (dict(dark=True, slots=(color(4, 1, 2, 3, 4, 5, 6),)), "이중 색조 미지원"),
            (dict(blend=1, slots=(color(5, 43),)), "구조 차이"),
        ):
            with self.subTest(options=options):
                _, info = self.merge(old, fixture(width=65, bones=(bone,), **options), expected)
                self.assertEqual(info["kept"], [{"name": "face", "why": why}])
                self.assertEqual((info["skipped"], info["slots"]), (1, 0))
                with self.assertRaisesRegex(ValueError, "공통 뼈"):
                    motion.transfer_clips(old, {"move": fixture(width=65, **options)})

    def test_missing_sprite_skips_only_attachment_and_keeps_other_channels(self):
        old = fixture(slots=(attachment(1), color(1, 10, 30, 50, 70)))
        src = fixture(width=70, sprite="missing", slots=(attachment(1), color(5, 90)))
        expected = fixture(slots=(color(5, 90), attachment(1), color(2, 10, 30, 50)))
        _, info = self.merge(old, src, expected)
        self.assertEqual(info["kept"], [{"name": "face", "why": "대상 부품 없음"}])
        self.assertEqual(info["slots"], 1)

    def test_multibyte_attachment_reference_is_reindexed_and_retimed(self):
        old = fixture(padding=128, slots=(color(2, 40, 50, 60),))
        src = fixture(width=66, slots=(attachment(1, duration=1),))
        expected = fixture(padding=128, slots=(attachment(129), color(2, 40, 50, 60)))
        _, info = self.merge(old, src, expected)
        self.assertEqual(info["ratio"], 2)


if __name__ == "__main__":
    unittest.main()
