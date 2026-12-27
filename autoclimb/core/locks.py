"""Cross-process file locks and evaluation slots."""

from __future__ import annotations

import fcntl
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


class RunLocks:
    def __init__(self, root: Path, parallel: int):
        self.lock_path = root / ".lock"
        self.slots_dir = root / ".slots"
        self.parallel = parallel

    @contextmanager
    def archive(self) -> Iterator[None]:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    @contextmanager
    def slot(self) -> Iterator[int]:
        """Cross-process bounded semaphore enforcing `max_parallel_evals` without a daemon."""
        self.slots_dir.mkdir(parents=True, exist_ok=True)
        n_slots = max(1, self.parallel)
        while True:
            for idx in range(n_slots):
                slot_file = self.slots_dir / f"slot_{idx}.lock"
                fh = slot_file.open("a+")
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    fh.close()
                    continue
                try:
                    yield idx
                finally:
                    try:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                    finally:
                        fh.close()
                return
            time.sleep(0.05)
