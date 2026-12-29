"""Transactional undo/redo of immutable document and view snapshots."""

from collections import Counter, deque
from dataclasses import fields

from .document import State


def buffers(value):
    """Visit all retained byte buffers, including source bundles and comparisons."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        yield value
    elif isinstance(value, State):
        for field in fields(value):
            yield from buffers(getattr(value, field.name))
    elif isinstance(value, dict):
        for item in value.values():
            yield from buffers(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from buffers(item)


class History:
    def __init__(self, max_steps=30, max_bytes=384 * 1024**2):
        if min(max_steps, max_bytes) < 0:
            raise ValueError("실행 취소 한도를 확인하세요.")
        self.max_steps = max_steps
        self.max_bytes = max_bytes
        self.undo = deque()
        self.redo = deque()
        self.used_bytes = 0

    def clear(self):
        self.undo.clear()
        self.redo.clear()
        self.used_bytes = 0

    def record(self, before, current, coalesce=False):
        # An edit after undo always starts a new branch, even mid-drag.
        if not coalesce or not self.undo or self.redo:
            self.undo.append(before)
        self.redo.clear()
        self.trim(current)

    def step(self, forward, current, apply):
        """Only change the stacks after the candidate renders successfully."""
        source, dest = (self.redo, self.undo) if forward else (self.undo, self.redo)
        if not source:
            return False
        candidate = source[-1]
        try:
            apply(candidate)
        except Exception as error:
            try:
                apply(current)
            except Exception as rollback:  # noqa: BLE001 - retain the original UI failure
                error.add_note(f"이전 화면 복원에도 실패했습니다 · {rollback}")
            raise
        source.pop()
        dest.append(current)
        self.trim(candidate, prefer_redo=not forward)
        return True

    def trim(self, current, *, prefer_redo=False):
        # The active document already owns its buffers. Shared data in either
        # stack costs extra only once, until its last history owner goes away.
        active = {id(buf) for buf in buffers(current)}
        sizes, owners = {}, Counter()
        for stack in (self.undo, self.redo):
            for entry in stack:
                for buf in buffers(entry):
                    ident = id(buf)
                    if ident not in active:
                        sizes[ident] = len(buf)
                        owners[ident] += 1
        self.used_bytes = sum(sizes.values())
        while (
            len(self.undo) + len(self.redo) > self.max_steps
            or self.used_bytes > self.max_bytes
        ):
            # Remove the furthest reachable step. On ties keep the latest
            # inverse operation so one click back remains possible if it fits.
            evict_undo = len(self.undo) > len(self.redo) or (
                len(self.undo) == len(self.redo) and prefer_redo
            )
            oldest = (self.undo if evict_undo else self.redo).popleft()
            for buf in buffers(oldest):
                ident = id(buf)
                if ident not in active:
                    owners[ident] -= 1
                    if not owners[ident]:
                        self.used_bytes -= sizes[ident]
