"""Batched persistence layer for the audit journal."""
from __future__ import annotations
import hashlib, json, os, threading, time
from pathlib import Path
from keystone_beta.audit_journal import AuditJournal


class BufferedJournal(AuditJournal):
    def __init__(self, path: Path, flush_every: int = 1000,
                 flush_interval: float = 1.0, secret=None):
        super().__init__(secret=secret)
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._flush_every = max(1, int(flush_every))
        self._flush_interval = float(flush_interval)
        self._dirty = 0
        self._last_flush = time.monotonic()
        self._io_lock = threading.RLock()

    def append(self, action, payload=None):
        with self._io_lock:
            entry = super().append(action, payload)
            self._dirty += 1
            now = time.monotonic()
            if (self._dirty >= self._flush_every
                    or (now - self._last_flush) >= self._flush_interval):
                self.flush()
            return entry

    def flush(self):
        with self._io_lock:
            if self._dirty <= 0:
                return 0
            batch = self._entries[-self._dirty:]
            with self._path.open("a", encoding="utf-8") as f:
                for e in batch:
                    f.write(json.dumps(e.to_dict(), sort_keys=True) + "\n")
                f.flush()
                os.fsync(f.fileno())
            self._dirty = 0
            self._last_flush = time.monotonic()
            return len(batch)

    def checkpoint(self, ckpt_dir: Path) -> dict:
        with self._io_lock:
            self.flush()
            if not self._entries:
                raise ValueError("empty journal")
            ckpt_dir = Path(ckpt_dir)
            ckpt_dir.mkdir(parents=True, exist_ok=True)
            last = self._entries[-1]
            root = hashlib.sha256(last.mac.encode()).hexdigest()
            rec = {"index": len(self._entries)-1, "seq": last.seq,
                   "mac": last.mac, "root": root}
            with (ckpt_dir / "checkpoints.jsonl").open("a") as f:
                f.write(json.dumps(rec, sort_keys=True) + "\n")
                f.flush()
                os.fsync(f.fileno())
            return rec

    def verify_from_checkpoint(self, ckpt: dict) -> int:
        with self._io_lock:
            start = int(ckpt["index"])
            if start < 0 or start >= len(self._entries):
                return start
            if self._entries[start].mac != ckpt["mac"]:
                return start
            for i in range(start + 1, len(self._entries)):
                if self._sign(self._entries[i]) != self._entries[i].mac:
                    return i
            return -1

    def close(self):
        self.flush()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
        return False


class BackpressureJournal(BufferedJournal):
    def __init__(self, *a, max_size: int = 100_000, **kw):
        super().__init__(*a, **kw)
        self._max = max(1, int(max_size))
        self._permits = threading.Semaphore(self._max)
        self._released = 0

    def append(self, action, payload=None):
        self._permits.acquire()
        try:
            return super().append(action, payload)
        except BaseException:
            self._permits.release()
            raise

    def flush(self):
        n = super().flush()
        for _ in range(n):
            self._permits.release()
        return n
