"""Local synthetic tests. No game files are used or changed."""
import json
import unittest
from unittest.mock import patch

import feature_fit as ff


class FeatureFallback(unittest.TestCase):
    def test_missing_optionals(self):
        with patch.object(ff, '_libraries', return_value=None):
            self.assertEqual(ff.match(b'test', b'test'), {})


@unittest.skipUnless(ff._libraries(), 'Optional OpenCV unavailable')
class FeatureRegistration(unittest.TestCase):
    def test_pose(self):
        cv, np = ff._libraries()
        rng = np.random.default_rng(1224)
        image = np.zeros((728, 1024, 4), np.uint8)
        for x, y, r in rng.integers((30, 30, 4), (994, 694, 18), (500, 3)):
            color = (*map(int, rng.integers(40, 240, 3)), 255)
            cv.circle(image, (int(x), int(y)), int(r), color, -1)
        pose = image.copy()
        # One region moves separately from the global position and scale.
        pose[120:310, 580:810] = 0
        pose[192:382, 594:824] = image[120:310, 580:810]
        scale = .59
        scaled = cv.resize(pose, None, fx=scale, fy=scale)
        target = np.zeros((700, 700, 4), np.uint8)
        target[28:28+scaled.shape[0],80:80+scaled.shape[1]] = scaled
        png = lambda arr: cv.imencode('.png', arr)[1].tobytes()
        out = ff.match(png(target), png(image))
        json.dumps(out, allow_nan=False)
        self.assertAlmostEqual(out['s'], scale, delta=.006)
        self.assertEqual(out['angle'], 0.)
        self.assertAlmostEqual(out['x'], 80, delta=1.5)
        self.assertAlmostEqual(out['y'], 28, delta=1.5)
        self.assertEqual(len(out['points']), out['total'])
        self.assertEqual(sum(out['mask']), out['inliers'])
        self.assertGreater(out['inliers'], 20)
        matches = np.array(out['points'])
        ref, src = matches[:, :2], matches[:, 2:]
        expected = src * scale + [80, 28]
        self.assertLess(np.median(np.linalg.norm((ref - expected)[out['mask']], axis=1)), 2)
        local = ref - expected - np.array([14,72])*scale
        self.assertGreater((np.linalg.norm(local, axis=1) < 3).sum(), 1)

    def test_reject_nonuniform_and_rotated(self):
        _, np = ff._libraries()
        pts = np.random.default_rng(11).uniform(0, 700, (300, 2))
        for target in [np.column_stack((-pts[:, 1], pts[:, 0])),
                       -pts, pts * [1., 1.7],
                       pts + np.column_stack((pts[:, 1] * .4, np.zeros(len(pts))))]:
            self.assertIsNone(ff._fixed_axes(pts, target, 1, 1, np))
        # Mild angular noise may fit, but no angle can enter the estimate.
        shift = np.column_stack((-pts[:, 1], pts[:, 0])) * .003
        scale, offset, mask = ff._fixed_axes(pts, pts + shift, 1, 1, np)
        self.assertAlmostEqual(scale, 1.)
        self.assertEqual(offset.shape, (2,))
        self.assertTrue(mask.all())

    def test_empty(self):
        cv, np = ff._libraries()
        raw = cv.imencode('.png', np.zeros((256, 256, 4), np.uint8))[1].tobytes()
        for invalid in (b'', raw[:20], raw):
            self.assertEqual(ff.match(invalid, raw), {})


if __name__ == '__main__':
    unittest.main()
