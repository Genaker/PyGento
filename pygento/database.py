"""Raw SQL on Magento's database, the same for MySQL and Postgres."""
import threading
import time
from functools import lru_cache

from sqlalchemy import bindparam, create_engine, inspect, text


@lru_cache(maxsize=1000)
def _statement(sql, lists):
    return text(sql).bindparams(*(bindparam(name, expanding=True) for name in lists))


class Database:
    def __init__(self, engine, seconds=5):
        """`seconds`: how long settings, stores and attributes are remembered."""
        self.engine = engine
        self.seconds = seconds
        self.is_postgres = engine.dialect.name == "postgresql"
        # CAST(... AS CHAR) is one letter on Postgres
        self.text_type = "TEXT" if self.is_postgres else "CHAR"
        self._known = {}
        self._lock = threading.RLock()

    @classmethod
    def connect(cls, url, pool_size=10, **options):
        # Every read stands alone: without transactions no BEGIN and ROLLBACK go over the network around it.
        # The times are in UTC, as Magento reads them.
        utc = {"options": "-c timezone=UTC"} if url.startswith("postgres") else {"init_command": "SET time_zone = '+00:00'"}
        engine = create_engine(url, isolation_level="AUTOCOMMIT", pool_reset_on_return=None, pool_size=pool_size,
                               max_overflow=0, pool_recycle=300, connect_args=utc)
        return cls(engine, **options)

    def select(self, sql, **values):
        """Rows as dicts. A list is for IN: select("... WHERE id IN :ids", ids=[1, 2])"""
        lists = tuple(name for name, value in values.items() if isinstance(value, (list, tuple, set)))
        values.update({name: list(values[name]) for name in lists})
        with self.engine.connect() as connection:
            return [dict(row) for row in connection.execute(_statement(sql, lists), values).mappings()]

    def one(self, sql, **values):
        return next(iter(self.select(sql, **values)), None)

    def remember(self, key, load, seconds=None):
        """load() once per key for a few seconds; many requests at once wait for the first one."""
        found = self._known.get(key)
        if found and found[0] > time.monotonic():
            return found[1]
        with self._lock:
            found = self._known.get(key)
            if found and found[0] > time.monotonic():
                return found[1]
            value = load()
            self._known[key] = (time.monotonic() + (self.seconds if seconds is None else seconds), value)
            return value

    def forget(self):
        self._known.clear()

    def has_table(self, name):
        return self.remember(("table", name), lambda: inspect(self.engine).has_table(name), 300)
