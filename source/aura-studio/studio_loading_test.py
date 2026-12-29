"""Concurrency and cache checks using synthetic inputs and temporary storage."""
import hashlib
import json
import os
import threading
import unittest
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import feature_fit
import studio as st


def fit():
    return dict(s=1., x=0., y=0., angle=0., points=[[i, i, i, i] for i in range(10)],
                mask=[True]*10, inliers=10, total=10)


class Loading(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, WB_STUDIO_CACHE_DIR=str(self.root/'cache')))
        self.enterContext(patch.multiple(st, _cached=OrderedDict(), _cache_bytes=0, _saved_versions=OrderedDict(),
                                         _inflight={}, _work_slots=threading.BoundedSemaphore(2)))

    def test_budget(self):
        self.assertEqual([st._worker_count(n) for n in (2, 4, 6, 8, 12, 24)], [2, 2, 3, 4, 6, 6])
        self.assertEqual(st._worker_count(12, 2<<30), 1)
        self.assertEqual(st._worker_count(12, 4<<30), 3)

    def test_shared_limit_and_warm_hits(self):
        arrivals = threading.Barrier(3, timeout=5)
        release = threading.Event()

        def produce(result):
            arrivals.wait()
            self.assertTrue(release.wait(5))
            return result

        warm = st.cached_response(('game', 0), lambda: (b'warm', None))
        with patch.object(feature_fit, 'match', side_effect=lambda *_: produce(fit())), \
                ThreadPoolExecutor(3) as pool:
            a = pool.submit(st.cached_response, ('game', 1), lambda: produce((b'one', None)))
            b = pool.submit(st.match_response, b'ref', b'src')
            try:
                arrivals.wait()
                self.assertFalse(st._work_slots.acquire(blocking=False))
                self.assertIsNone(st.cached_response(('game', 1), None, lookup_only=True))
                self.assertEqual(pool.submit(st.cached_response, ('game', 0), None).result(2), warm)
            finally:
                release.set()
            self.assertEqual(a.result()[0], b'one')
            self.assertEqual(json.loads(b.result()), fit())

    def test_single_flight_error_and_retry(self):
        joined = threading.Event()

        class ObservedFuture(Future):
            def result(self, *args, **kwargs):
                joined.set()
                return super().result(*args, **kwargs)

        def fail():
            self.assertTrue(joined.wait(5))
            raise ValueError('retry')

        key = ('mod', 'same')
        with patch.object(st, 'Future', ObservedFuture), ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(st.cached_response, key, fail) for _ in range(2)]
            for job in jobs:
                with self.assertRaisesRegex(ValueError, 'retry'):
                    job.result(6)
        self.assertEqual(st._inflight, {})
        self.assertEqual(st.cached_response(key, lambda: (b'ok', None))[0], b'ok')
        self.assertEqual(st._cache_bytes, 2)

    def test_mod_revisions_and_immutable_input(self):
        raw, overlay = self.root/'test', self.root/'overlay'
        raw.write_bytes(b'input')
        item = dict(source=str(raw), stable_name='test', source_sha=st.core.digest(b'input'))

        def load(*_):
            return {'input.png': overlay.read_bytes() if overlay.exists() else raw.read_bytes()}

        with patch.object(st.mod_slots.leader_override, 'location', return_value=overlay), \
                patch.object(st.mod_slots, 'assets', side_effect=load) as decode:
            first = st.mod_response(item)
            self.assertEqual(st.mod_response(item, lookup_only=True), first[1])
            self.assertEqual(st.mod_response(item), first)
            decode.assert_called_once()
            overlay.write_bytes(b'edited')
            self.assertIsNone(st.mod_response(item, lookup_only=True))
            self.assertNotEqual(st.mod_response(item), first)
            self.assertEqual(raw.read_bytes(), b'input')
            raw.write_bytes(b'other')
            with self.assertRaises(ValueError):
                st.mod_response(item)

    def test_timeline_change_invalidates_warm_response(self):
        path = self.root/'timeline'
        path.write_bytes(b'abc')
        dep = dict(name='timeline', hash=st._content_id(hashlib.md5(b'abc').digest()), size=3)
        cat = SimpleNamespace(signature='current', path=lambda _: path)
        row = dict(resource='rig', name='rig', kind='vs')
        with patch.object(st, '_source', return_value=(b'raw', dict(hash='h', key=1), cat)), \
                patch.object(st, '_backup_files', return_value=[]), \
                patch.object(st, '_resolve_motion', return_value=({'rig.png': b'img'}, dep)):
            _, version = st.game_response(row)
            self.assertEqual(st.game_response(row, lookup_only=True), version)
            path.write_bytes(b'xyz')
            self.assertIsNone(st.game_response(row, lookup_only=True))
            self.assertEqual(st._cache_bytes, 0)

    def test_saved_revision_and_changed_payload(self):
        with patch.object(st.studio_save, 'assets', return_value={'input.png': b'first'}) as read:
            _, version = st.saved_response(1, 'r1', 0)
            self.assertEqual(st.saved_response(1, 'r1', 0, lookup_only=True), version)
            self.assertIsNone(st.saved_response(1, 'r2', 0, lookup_only=True))
            read.return_value = {'input.png': b'changed'}
            self.assertIsNone(st.saved_response(1, 'r1', 0, lookup_only=True))
            self.assertNotEqual(st.saved_response(1, 'r2', 0)[1], version)
            self.assertEqual(st._cache_bytes, 0)

    def test_fit_disk_hit_and_recoverable_errors(self):
        with patch.object(feature_fit, 'match', return_value=fit()) as compute:
            self.assertEqual(json.loads(st.match_response(b'ref', b'src')), fit())
            st._cached.clear()
            st._cache_bytes = 0
            self.assertEqual(json.loads(st.match_response(b'ref', b'src')), fit())
            compute.assert_called_once()
            with patch.object(st.studio_cache, 'read_fit', side_effect=OSError), \
                    patch.object(st.studio_cache, 'write_fit', side_effect=OSError) as write:
                compute.return_value = {}
                self.assertEqual(st.match_response(b'ref', b'other'), b'{}')
                write.assert_not_called()
                compute.return_value = fit()
                self.assertEqual(json.loads(st.match_response(b'ref', b'other')), fit())
                write.assert_called_once()

if __name__ == '__main__':
    unittest.main()
