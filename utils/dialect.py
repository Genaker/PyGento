"""
The differences between MySQL/MariaDB and Postgres (PostGento), in one place.

Everything else in PyGento is built with SQLAlchemy and is the same for both
databases. What cannot be written once is here: an insert that updates the
rows that exist already, and the ids of rows that were just inserted.
"""
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import Integer
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.postgresql import TEXT
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.postgresql.base import ischema_names

# PostGento keeps SKUs, emails and similar columns in citext, a text type that
# ignores case like MySQL does. SQLAlchemy 1.4 does not know it when it reads
# the columns of a table.
ischema_names.setdefault("citext", TEXT)


def is_postgres(conn):
    return conn.dialect.name == "postgresql"


def insert_with_ids(conn, table, rows, id_column, key_column):
    """Inserts `rows` with one statement. Returns key_column -> new id.

    MySQL only reports the first id; InnoDB gives consecutive ids to the rows
    of one insert, so the others are counted from it. Postgres does not
    promise that, but returns the id of every row.
    """
    if is_postgres(conn):
        stmt = table.insert().values(rows).returning(table.c[key_column], table.c[id_column])
        return {key: new_id for key, new_id in conn.execute(stmt)}

    first_id = conn.execute(table.insert(), rows).lastrowid
    return {row[key_column]: first_id + i for i, row in enumerate(rows)}


def upsert(conn, table, rows, key_columns, update_column):
    """Inserts `rows` with one statement; where a row with the same
    `key_columns` exists, sets its `update_column` instead."""
    if not is_postgres(conn):
        stmt = mysql_insert(table).values(rows)
        conn.execute(stmt.on_duplicate_key_update({update_column: stmt.inserted[update_column]}))
        return

    # One Postgres statement may not change the same row twice. On MySQL the
    # last value wins, so only the last one is sent.
    last_rows = {tuple(row[column] for column in key_columns): row for row in rows}
    rows = list(last_rows.values())
    if isinstance(table.c[update_column].type, Integer):
        rows = [{**row, update_column: _whole_number(row[update_column])} for row in rows]

    stmt = postgres_insert(table).values(rows)
    conn.execute(
        stmt.on_conflict_do_update(
            index_elements=list(key_columns), set_={update_column: stmt.excluded[update_column]}
        )
    )


def _whole_number(value):
    """MySQL reads the text '1.0' as 1 and '12.5' as 13 for an integer column,
    Postgres rejects both. A text that is not a number stays as it is, and the
    database reports it."""
    if not isinstance(value, str):
        return value
    try:
        return int(Decimal(value).to_integral_value(ROUND_HALF_UP))
    except (InvalidOperation, OverflowError, ValueError):
        return value
