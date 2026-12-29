"""Bounded native editor caches. No QWidget, pixmap or GL operation runs here."""

from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Lock, local
import ctypes
import os

from .rig import Rig

MIB = 1024**2
TOTAL = 4096 * MIB
# The remaining 1.5 GiB is deliberately not filled by background reads.
WORKSPACE = TOTAL - 1536 * MIB


def private_bytes():
    """Committed private memory. Do not count shared DLL pages as image cache."""
    if os.name != "nt":
        return 0

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong),
            ("faults", ctypes.c_ulong),
            ("values", ctypes.c_size_t * 9),
        ]

    result = Counters()
    result.cb = ctypes.sizeof(result)
    if ctypes.windll.psapi.GetProcessMemoryInfo(
        ctypes.c_void_p(-1), ctypes.byref(result), result.cb
    ):
        return result.values[8]
    return 0


def byte_count(value, seen=None):
    """Approximate live payload without counting shared snapshots twice."""
    seen = set() if seen is None else seen
    if id(value) in seen:
        return 0
    seen.add(id(value))
    if isinstance(value, (bytes, bytearray, memoryview)):
        return len(value)
    if isinstance(value, dict):
        return sum(byte_count(item, seen) for item in value.values())
    if isinstance(value, (tuple, list)):
        return sum(byte_count(item, seen) for item in value)
    return 0


class Lru:
    """Coalesce simultaneous requests. Decode and wait outside the lock."""

    def __init__(self, budget, count=128):
        self.lock = Lock()
        self.limit = budget
        self.count = count
        self.used = 0
        self.entries = OrderedDict()
        self.pending = {}

    def get(self, key, create):
        with self.lock:
            if key in self.entries:
                self.entries.move_to_end(key)
                return self.entries[key][0]
            ticket = self.pending.get(key)
            if ticket is None:
                self.pending[key] = ticket = Future()
                owner = True
            else:
                owner = False
        if not owner:
            return ticket.result()
        try:
            result, cost = create()
            with self.lock:
                if cost <= self.limit:
                    self.entries[key] = (result, cost)
                    self.used += cost
                    self._trim(self.limit)
            ticket.set_result(result)
            return result
        except BaseException as exc:
            ticket.set_exception(exc)
            raise
        finally:
            with self.lock:
                self.pending.pop(key, None)

    def _trim(self, budget):
        while self.entries and (self.used > budget or len(self.entries) > self.count):
            self.used -= self.entries.popitem(last=False)[1][1]

    def trim(self, budget=0):
        with self.lock:
            self._trim(budget)


class TextureStore(Lru):
    def __init__(self, decoder):
        super().__init__(768 * MIB)
        self.decoder = decoder

    def decode(self, png, pma=False):
        def create():
            image = self.decoder(png, pma)
            return (png, image), image.sizeInBytes() + len(png)

        # The cache owns png as long as its identity is a key.
        return self.get((id(png), pma), create)[1]


class WorkerRig:
    """QuickJS context lifetime stays entirely on its owning worker thread.

    An idle rig queues no tasks. Eviction frees its executor as soon as the
    current view no longer references it, separate from the prefetch queue.
    """

    def __init__(self, files):
        self.token = object()
        self._worker = ThreadPoolExecutor(1, thread_name_prefix="spine")
        self._owner = local()

        def initialize():
            rig = self._owner.rig = Rig(files)
            names = (
                "page",
                "width",
                "height",
                "pma",
                "skin",
                "clips",
                "regions",
                "usage",
                "refs",
                "physics",
                "dark_slots",
                "uvs",
            )
            return {name: getattr(rig, name) for name in names}, rig._ctx.memory()[
                "memory_used_size"
            ]

        data, self.bytes = self._worker.submit(initialize).result()
        self.__dict__.update(data)
        self.visible = set()
        self._bounds = {}

    def clip_usage(self, names):
        return self._worker.submit(lambda: self._owner.rig.clip_usage(names)).result()

    def bounds(self, name):
        if name not in self._bounds:
            self._bounds[name] = self._worker.submit(
                lambda: self._owner.rig.bounds(name)
            ).result()
        return self._bounds[name]

    def buffers(self, name, t, elapsed=None):
        result = self._worker.submit(
            lambda: self._owner.rig.buffers(name, t, elapsed)
        ).result()
        self.visible = result[2]
        return result

    @property
    def mesh_order(self):
        return self._worker.submit(lambda: self._owner.rig.mesh_order).result()

    def __del__(self):
        if hasattr(self, "_worker"):
            self._worker.shutdown(wait=False, cancel_futures=True)


class RigStore(Lru):
    def __init__(self):
        super().__init__(256 * MIB, 10)

    @staticmethod
    def _key(files):
        return tuple(sorted((name, id(data)) for name, data in files.items()))

    def cached(self, files):
        key = self._key(files)
        with self.lock:
            if key in self.entries:
                self.entries.move_to_end(key)
                return self.entries[key][0][1]
        return None

    def rig(self, files):
        def create():
            rig = WorkerRig(files)
            return (files, rig), byte_count(files) + rig.bytes + byte_count(rig.uvs)

        # Freezing the document copies the mapping, never its immutable buffers.
        # Retain the bytes alongside their identities for the life of this key.
        return self.get(self._key(files), create)[1]


class Slots:
    """Only the GUI thread mutates the numbered slot cache."""

    def __init__(self):
        self.items = OrderedDict()
        self.limit = 1024 * MIB

    def put(self, n, rows):
        self.items[n] = rows
        self.items.move_to_end(n)
        self.trim(self.limit)

    def get(self, n):
        if n in self.items:
            self.items.move_to_end(n)
        return self.items.get(n)

    def drop(self, n):
        self.items.pop(n, None)

    def trim(self, budget=0):
        while self.items and byte_count(self.items) > budget:
            self.items.popitem(last=False)
