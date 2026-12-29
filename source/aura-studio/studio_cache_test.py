"""Synthetic tests. All disk writes stay in temporary cache directories."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import feature_fit
import studio_cache as cache


def picture(dx=0):
    cv, np = feature_fit._libraries()
    image = np.zeros((320, 320, 3), np.uint8)
    for i in range(200):
        x, y, r = 20 + i * 71 % 270 + dx, 20 + i * i * 7 % 272, i % 8 + 2
        cv.circle(image, (x,y), r, (i, (i*61) % 256, 255-i), -1)
    return cv.imencode('.png', image)[1].tobytes()


KEY = 'a' * 64
NOTES = {'notes': ['테스트']}
FALLBACK = {'p': {'x': -1.25, 'y': 4, 's': .75}, 'points': [], 'inliers': 0}
FIT = dict(x=0., y=0., s=1., angle=0., inliers=10, total=10,
           points=[[i, i, i, i] for i in range(10)], mask=[True]*10)


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, WB_STUDIO_CACHE_DIR=str(self.root)))

    def test_persistence_and_invalidation(self):
        ref, src = b'\x89PNG-ref', b'\x89PNG-src'
        self.assertTrue(cache.write_fit(ref, src, FIT))
        self.assertTrue(cache.write_analysis(KEY, NOTES))
        self.assertEqual(cache.read_fit(ref, src), FIT)
        self.assertIsNone(cache.read_fit(src, ref))
        self.assertIsNone(cache.read_fit(ref, src+b'changed'))
        self.assertIsNone(cache.read_fit(ref+b'changed', src))
        self.assertIsNone(cache.read_analysis('b'*64))
        with patch.object(cache, '_FIT_VERSION', b'future'), patch.object(cache, '_ANALYSIS_VERSION', b'future'):
            self.assertIsNone(cache.read_fit(ref, src))
            self.assertIsNone(cache.read_analysis(KEY))
        command = "import studio_cache as c; print(len(c.read_analysis('a'*64)['notes']))"
        self.assertEqual(subprocess.check_output([sys.executable, '-B', '-c', command],
                                                cwd=Path(__file__).parent).strip(), b'1')
        for path in self.root.iterdir():
            self.assertNotIn(b'\x89PNG', path.read_bytes())
            self.assertNotIn(KEY, path.name)

    @unittest.skipUnless(feature_fit._libraries(), 'Optional OpenCV unavailable')
    def test_real_registration(self):
        ref, src = picture(5), picture()
        before = (bytes(bytearray(ref)), bytes(bytearray(src)))
        fit = feature_fit.match(ref, src)
        self.assertTrue(cache.write_fit(ref, src, fit))
        result = cache.read_fit(ref, src)
        self.assertEqual(result, fit)
        self.assertEqual(result['angle'], 0)
        self.assertAlmostEqual(result['s'], 1, delta=.01)
        self.assertAlmostEqual(result['x'], 5, delta=.3)
        self.assertAlmostEqual(result['y'], 0, delta=.3)
        self.assertEqual(before, (ref, src))

    def test_invalid_metadata(self):
        for changes in [dict(angle=.01), dict(s=-1), dict(s=0), dict(s=True), dict(sx=2),
                        dict(x=float('nan')), dict(y=float('inf')), dict(mask=[]),
                        dict(points=[[1, 2, 3]]*10), dict(inliers=4), dict(file='x.png')]:
            self.assertFalse(cache.write_fit(b'a', b'b', dict(FIT, **changes)))
        self.assertFalse(cache.write_fit(b'a', b'b', {}))
        for key in ['../bad', 'A'*64, KEY+'a', None]:
            self.assertFalse(cache.write_analysis(key, NOTES))
            self.assertIsNone(cache.read_analysis(key))
        for bad in [None, {}, {'notes': [1]}, {'notes': ['x']*257}, {'notes': ['x'*513]},
                    {'notes': ['data:image/png;base64,...']}, dict(FALLBACK, points=[1]),
                    dict(FALLBACK, inliers=True), dict(FALLBACK, image='file.png'),
                    dict(FALLBACK, p=dict(FALLBACK['p'], s=-.1)),
                    dict(FALLBACK, p=dict(FALLBACK['p'], angle=1))]:
            self.assertFalse(cache.write_analysis(KEY, bad))
        self.assertEqual(list(self.root.iterdir()), [])
        for valid in [FALLBACK, dict(FALLBACK, points=FIT['points'], inliers=10), {'notes': []}, NOTES]:
            self.assertTrue(cache.write_analysis(KEY, valid))
            self.assertEqual(cache.read_analysis(KEY), valid)

    def test_corruption_and_recovery(self):
        cache.write_analysis(KEY, NOTES)
        path, = self.root.iterdir()
        digest = bytes.fromhex(path.stem)
        wrong = json.dumps({'notes': [False]}).encode()
        for bad in [b'broken', path.read_bytes()[:-1], hashlib.sha256(digest + wrong).digest() + wrong]:
            path.write_bytes(bad)
            self.assertIsNone(cache.read_analysis(KEY))
            self.assertTrue(cache.write_analysis(KEY, NOTES))
            self.assertEqual(cache.read_analysis(KEY), NOTES)
        with patch.dict(os.environ, WB_STUDIO_CACHE_DIR=str(path)):
            self.assertIsNone(cache.read_analysis(KEY))
            self.assertFalse(cache.write_analysis(KEY, NOTES))

    def test_expiry_and_limits(self):
        unrelated = self.root / 'other.txt'
        unrelated.write_text('keep')
        cache.write_analysis(KEY, NOTES)
        old, = self.root.glob('*.wbmeta')
        stamp = time.time() - cache._MAX_AGE - 10
        os.utime(old, (stamp, stamp))
        self.assertIsNone(cache.read_analysis(KEY))
        self.assertFalse(old.exists())
        with patch.object(cache, '_MAX_FILES', 2):
            for char in 'abc':
                cache.write_analysis(char*64, NOTES)
            self.assertEqual(len(list(self.root.glob('*.wbmeta'))), 2)
        with patch.object(cache, '_MAX_BYTES', 80):
            cache.write_analysis('d'*64, NOTES)
            self.assertLessEqual(sum(p.stat().st_size for p in self.root.glob('*.wbmeta')), 80)
        self.assertEqual(unrelated.read_text(), 'keep')

    def test_test_mode_and_threads(self):
        with patch.object(sys, 'argv', ['studio.py', '--test']):
            self.assertEqual(cache._folder(), self.root)
            with patch.dict(os.environ, WB_STUDIO_CACHE_DIR=''):
                self.assertNotEqual(cache._folder(), self.root)
                self.assertEqual(cache._folder(), Path(cache._test_dir().name))
        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertTrue(all(pool.map(lambda i: cache.write_analysis(KEY, {'notes':[str(i)]}), range(20))))
        self.assertEqual(len(list(self.root.iterdir())), 1)
        self.assertIn(cache.read_analysis(KEY)['notes'][0], map(str, range(20)))


if __name__ == '__main__':
    unittest.main()
