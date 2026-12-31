"""Raw SQL on Magento's database, the same for MySQL and Postgres."""
import re
import threading
import time
from functools import lru_cache

from sqlalchemy import create_engine, inspect

NAME = re.compile(r"(?<![:\w\\]):(\w+)(?!:)")
NOTHING = "SELECT 1 FROM (SELECT 1) AS nothing WHERE 1 != 1"


@lru_cache(maxsize=2000)
def _for_driver(sql, sizes):
    """`:name` the way the drivers take it; a list gets a place for each of its values."""
    sizes = dict(sizes)

    def place(found):
        name = found[1]
        if name not in sizes:
            return f"%({name})s"
        return "(" + (", ".join(f"%({name}_{at})s" for at in range(sizes[name])) or NOTHING) + ")"

    return NAME.sub(place, sql.replace("%", "%%"))


class Database:
    def __init__(self, engine, seconds=5):
        """`seconds`: how long settings, stores and attributes are remembered."""
        self.engine = engine
        self.seconds = seconds
        self.is_postgres = engine.dialect.name == "postgresql"
        # CAST(... AS CHAR) is one letter on Postgres
        self.text_type = "TEXT" if self.is_postgres else "CHAR"
        self.watch = None  # a function that is told every query, for tests
        self._known = {}
        self._lock = threading.RLock()

    @classmethod
    def connect(cls, url, pool_size=10, prepared=True, **options):
        """`prepared`: Postgres keeps the plan of a query that a connection repeats. False behind a PgBouncer older than
        1.21 in transaction mode, which gives every query another connection."""
        # Every read stands alone: without transactions no BEGIN and ROLLBACK go over the network around it.
        # The times are in UTC, as Magento reads them.
        settings = {"init_command": "SET time_zone = '+00:00'"}
        if url.startswith("postgres"):
            settings = {"options": "-c timezone=UTC", "prepare_threshold": 5 if prepared else None}
        engine = create_engine(url, isolation_level="AUTOCOMMIT", pool_reset_on_return=None, pool_size=pool_size,
                               max_overflow=0, pool_recycle=300, connect_args=settings)
        return cls(engine, **options)

    def select(self, sql, **values):
        """Rows as dicts. A list is for IN: select("... WHERE id IN :ids", ids=[1, 2])

        The query goes straight to the driver, on a connection of SQLAlchemy's pool."""
        sizes = tuple((name, len(value)) for name, value in values.items() if isinstance(value, (list, tuple, set)))
        for name, _ in sizes:
            values.update({f"{name}_{at}": value for at, value in enumerate(values.pop(name))})
        sql = _for_driver(sql, sizes)
        if self.watch:
            self.watch(sql)
        connection = self.engine.raw_connection()
        try:
            cursor = connection.cursor()
            cursor.execute(sql, values)
            names = [column[0] for column in cursor.description]
            rows = [dict(zip(names, row)) for row in cursor.fetchall()]
            cursor.close()
            return rows
        except Exception as error:
            if self.engine.dialect.is_disconnect(error, connection.dbapi_connection, None):
                connection.invalidate()  # the pool opens a new one in its place
            raise
        finally:
            connection.close()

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
