"""Short-lived immutable JSON responses, scoped to one HTTP server and one audited snapshot."""
from collections import OrderedDict
import threading
import time


class AnalysisCache:
    def __init__(self, limit=16 * 1024 * 1024, lifetime=3.0):
        self.limit = limit
        self.lifetime = lifetime
        self.size = 0
        self.entries = OrderedDict()
        self.window = None
        # Simultaneous large sqlite3 fetches contend for the Python interpreter at every
        # converted column. Keep bulk computation serial, outside auth, small reads and I/O.
        self.compute = threading.Lock()

    def get(self, key, produce):
        with self.compute:
            now = time.monotonic()
            while self.entries and next(iter(self.entries.values()))[0] <= now:
                self._evict()
            if key in self.entries:
                return self.entries[key][1]
            raw = produce()
            size = len(raw)
            if size <= self.limit:
                while self.size + size > self.limit or len(self.entries) >= 32:
                    self._evict()
                self.entries[key] = (time.monotonic() + self.lifetime, raw)
                self.size += size
            return raw

    def _evict(self):
        _, (_, raw) = self.entries.popitem(last=False)
        self.size -= len(raw)

    def measurements(self, key, vins, load):
        """Called only inside get's compute lock. Consumers treat rows as read-only."""
        if self.window:
            expires, scope, available, grouped = self.window
            if expires <= time.monotonic():
                self.window = None
            elif scope == key and available.issuperset(vins):
                return {pid: [r for r in rows if r["vin"] in vins] for pid, rows in grouped.items()}
        grouped = load()
        if len(vins) <= 1000 and sum(map(len, grouped.values())) <= 25000:
            self.window = (time.monotonic() + self.lifetime, key, frozenset(vins), grouped)
        return grouped
