import os
import time

from engine import load_indexes
from find import FileData
from service.rwlock import ReadWriteLock


class IndexCache:
    def __init__(self):
        self.forward_index = []
        self.reverse_index = []
        self.contains_index = None
        self.loaded_at = None
        self.load_seconds = 0.0
        self._lock = ReadWriteLock()
        self.forward_path = os.environ.get(
            "INDEX_FORWARD_PATH", "/data/sorted_files.csv"
        )
        self.reverse_path = os.environ.get(
            "INDEX_REVERSE_PATH", "/data/rev_sorted_files.csv"
        )
        self.contains_path = os.environ.get(
            "INDEX_CONTAINS_PATH", "/data/contains.idx"
        )

    @property
    def is_loaded(self):
        return self.loaded_at is not None

    def load(self):
        with self._lock.write_lock():
            self._load_unlocked()

    def load_if_present(self):
        """Load the file index, if there is one. CSV collections work without it."""
        if os.path.exists(self.forward_path):
            self.load()

    def refresh(self):
        with self._lock.write_lock():
            self._load_unlocked()
        return self.stats()

    def _load_unlocked(self):
        started_at = time.perf_counter()
        forward_index, reverse_index, contains_index = load_indexes(
            self.forward_path, self.reverse_path, self.contains_path, make=FileData._make
        )
        self.forward_index = forward_index
        self.reverse_index = reverse_index
        self.contains_index = contains_index
        self.load_seconds = time.perf_counter() - started_at
        self.loaded_at = time.time()

    def read_lock(self):
        return self._lock.read_lock()

    def write_lock(self):
        return self._lock.write_lock()

    def stats(self):
        return {
            "loaded": self.is_loaded,
            "forward_files": len(self.forward_index),
            # The reversed index has one entry per distinct name, covering every file.
            "reverse_files": len(self.forward_index),
            "distinct_names": len(self.reverse_index),
            "contains_index": self.contains_index is not None,
            "load_seconds": round(self.load_seconds, 3),
            "loaded_at": self.loaded_at,
            "forward_path": self.forward_path,
            "reverse_path": self.reverse_path,
        }


index_cache = IndexCache()
