from __future__ import annotations

import atexit
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TextIO, cast

from django.conf import settings
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.backends.sqlite3.base import DatabaseWrapper as DjangoSQLiteDatabaseWrapper
from django.db.backends.sqlite3.base import SQLiteCursorWrapper as DjangoSQLiteCursorWrapper
from django.db.backends.sqlite3.schema import DatabaseSchemaEditor as DjangoSQLiteSchemaEditor
from rich.console import Console


def _memory_headroom() -> int:
    # Only retain larger caches when the host reports spare bytes after
    # accounting for its process limits and memory reserves.
    headroom = getattr(settings, "SQLITE_MEMORY_HEADROOM", None)
    return headroom() if headroom else 0


def _sqlite_lock_retry_timeout() -> float:
    return getattr(settings, "SQLITE_LOCK_RETRY_TIMEOUT", 60.0)


def _sqlite_lock_retry_interval() -> float:
    return getattr(settings, "SQLITE_LOCK_RETRY_INTERVAL", 5.0)


def sqlite_lock_holders(db_path: Path) -> list[str]:
    """List visible local processes with the database or its journal files open.

    An open file alone does not identify which process holds a write lock.
    """
    import psutil

    db_path = db_path.resolve()
    db_sidecars = {
        db_path,
        db_path.with_name(f"{db_path.name}-wal"),
        db_path.with_name(f"{db_path.name}-shm"),
        db_path.with_name(f"{db_path.name}-journal"),
    }
    holders: list[str] = []
    for proc in psutil.process_iter(["pid", "ppid", "name", "status"]):
        try:
            open_files = proc.open_files()
        except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess, RuntimeError):
            continue
        for open_file in open_files:
            try:
                open_path = Path(open_file.path).resolve()
            except (OSError, RuntimeError):
                continue
            if open_path in db_sidecars:
                info = proc.info
                # Process arguments can contain credentials. Report only the executable name.
                holders.append(f"pid={info['pid']} ppid={info['ppid']} {info['status']} {info['name']}")
                break
    return holders


def log_sqlite_lock_holders(console: Console, *, db_path: Path, limit: int = 8) -> None:
    holders = sqlite_lock_holders(db_path)
    if holders:
        console.print("[yellow]    DB holders:[/yellow]")
        for holder in holders[:limit]:
            console.print(f"    - {holder}", style="yellow", markup=False)
        if len(holders) > limit:
            console.print(f"[yellow]    ... {len(holders) - limit} more[/yellow]")
    else:
        console.print(f"[yellow]    No local process with {db_path.name} open was visible to this user.[/yellow]")


def sqlite_lock_error(error: BaseException) -> bool:
    """Return `True` for a Django or SQLite operational error reporting a locked database or table."""
    from django.db import OperationalError as DjangoOperationalError

    message = str(error).lower()
    return isinstance(error, (sqlite3.OperationalError, DjangoOperationalError)) and (
        "database is locked" in message or "database table is locked" in message
    )


@contextmanager
def sqlite_immediate_transaction_mode(using: str):
    """Use `BEGIN IMMEDIATE` for SQLite transactions started inside this block.

    Enter this context before `transaction.atomic()` to reserve the writer at the start of the transaction.
    """
    from django.db import connections

    connection = connections[using]
    if connection.vendor != "sqlite":
        yield
        return

    connection.ensure_connection()
    previous_mode = connection.transaction_mode
    connection.transaction_mode = "IMMEDIATE"
    try:
        yield
    finally:
        connection.transaction_mode = previous_mode


def run_db_optimize() -> None:
    """Call during idle time to let SQLite refresh stale query planner statistics on the default database.

    ```python
    from django_sqlite_backend.base import run_db_optimize

    run_db_optimize()
    ```
    """
    from django.db import connection

    if connection.vendor != "sqlite":
        return
    try:
        with connection.cursor() as cursor:
            # Include tables this runner connection has not queried (0x10000)
            # and retain optimize's bounded sampling option (0x10).
            cursor.execute("PRAGMA optimize = 0x10012")
    except Exception:  # noqa: BLE001 - Optional maintenance must not interrupt other work.
        return


def retry_sqlite_locks(action: Callable[[], Any], *, label: str, stderr: TextIO | None = None) -> Any:
    """Run `action()` and return its result.

    On a lock error, close database connections and retry the entire operation. Only use this for work that
    can safely run again. The label appears in retry messages.
    """
    from django.db import OperationalError, connections

    console = Console(file=stderr or None, stderr=stderr is None)
    started_at = time.monotonic()
    retry_timeout = _sqlite_lock_retry_timeout()
    retry_interval = _sqlite_lock_retry_interval()
    while True:
        try:
            return action()
        except (OperationalError, sqlite3.OperationalError) as err:
            if not sqlite_lock_error(err):
                raise
            if retry_timeout:
                remaining = retry_timeout - (time.monotonic() - started_at)
                if remaining <= 0:
                    raise
                sleep_for = min(retry_interval, remaining)
            else:
                sleep_for = retry_interval

        connections.close_all()
        console.print(f"[yellow][*] SQLite database is locked while {label}; retrying in {sleep_for:g}s...[/yellow]")
        log_sqlite_lock_holders(console, db_path=Path(connections["default"].settings_dict["NAME"]))
        with console.status("[yellow]Waiting for SQLite database lock to clear...[/yellow]", spinner="dots"):
            time.sleep(sleep_for)


def _format_sql(query: str) -> str:
    # Bound the diagnostic to the operation and target. Raw SQL, bound
    # values and even SELECT expressions can contain user secrets.
    match = re.match(r'^\s*(INSERT INTO|UPDATE|DELETE FROM) "?([A-Za-z0-9_]+)"?', query, flags=re.IGNORECASE)
    if match:
        return f"{match.group(1).upper()} {match.group(2)}"
    verb = re.match(r"\s*([A-Za-z]+)", query)
    return verb[1].upper() if verb else "SQL"


def _log_locked_database(query: str, db_path: Path, *, attempt: int, elapsed: float, retry_interval: float) -> None:
    console = Console(stderr=True)
    console.print(
        f"[yellow][*] SQLite database is locked for {elapsed:.0f}s; retrying in {retry_interval:g}s... attempt={attempt}[/yellow]",
    )
    console.print(f"[yellow]    Query: {_format_sql(query)}[/yellow]")
    log_sqlite_lock_holders(console, db_path=db_path)


def _connection_in_transaction(connection) -> bool:
    try:
        return bool(connection and connection.in_transaction)
    except (AttributeError, sqlite3.Error):
        return False


def _is_inside_atomic(db_wrapper) -> bool:
    return bool(db_wrapper is not None and getattr(db_wrapper, "in_atomic_block", False))


def _abort_locked_database(query: str, *, elapsed: float) -> None:
    raise sqlite3.OperationalError(
        f"SQLite database remained locked for {elapsed:.0f}s while running {_format_sql(query)}; aborting instead of retrying indefinitely",
    )


def _retry_locked_database(action, query: str, *, db_wrapper):
    attempt = 0
    started_at = time.monotonic()
    while True:
        try:
            return action()
        except Exception as err:
            if not sqlite_lock_error(err):
                raise
            # A caller-owned transaction must remain intact on failure. Django
            # clears in_atomic_block before COMMIT; SQLite's transaction flag
            # also covers explicit BEGIN and set_autocommit(False) callers.
            if _is_inside_atomic(db_wrapper) or _connection_in_transaction(getattr(db_wrapper, "connection", None)):
                raise
            attempt += 1
            elapsed = time.monotonic() - started_at
            retry_timeout = _sqlite_lock_retry_timeout()
            retry_interval = _sqlite_lock_retry_interval()
            _log_locked_database(
                query, Path(db_wrapper.settings_dict["NAME"]), attempt=attempt, elapsed=elapsed, retry_interval=retry_interval
            )
            if retry_timeout and elapsed >= retry_timeout:
                _abort_locked_database(query, elapsed=elapsed)
            time.sleep(retry_interval)


class SQLiteCursorWrapper(DjangoSQLiteCursorWrapper):
    def execute(self, query, params=None):
        if params is None:
            return _retry_locked_database(
                lambda: super(SQLiteCursorWrapper, self).execute(query),
                query,
                db_wrapper=self.db_wrapper,
            )
        param_names = list(params) if isinstance(params, Mapping) else None
        converted_query = self.convert_query(query, param_names=param_names)
        return _retry_locked_database(
            lambda: super(DjangoSQLiteCursorWrapper, self).execute(converted_query, cast(dict[str, object] | Sequence[object], params)),
            converted_query,
            db_wrapper=self.db_wrapper,
        )

    def executemany(self, query, param_list):
        # In autocommit, earlier rows may already be durable when a later row
        # fails. Replaying the batch can duplicate writes. Preserve Django's
        # error and transaction semantics, without materializing the iterator.
        return super().executemany(query, param_list)


# WHY: Django's ASGI handler runs each request's sync code in a brand-new
# thread (asgiref ThreadSensitiveContext), so thread-local connections never
# outlive one request. Avoid repeating SQLite function and PRAGMA setup.
# A cleanly closed autocommit connection is parked here
# for the next thread. Idle connections hold no locks, and they are checked out
# exclusively (Django already opens SQLite with check_same_thread=False).
_IDLE_CONNECTIONS: dict[tuple, list[tuple[tuple[int, int], sqlite3.Connection]]] = {}
_IDLE_CONNECTIONS_LOCK = threading.Lock()
# Retain a bounded number of handles after a burst. Their page caches avoid
# repeated reads and filesystem decompression; release idle pages under pressure.
# Active requests can still open independent connections.
_MAX_IDLE_CONNECTIONS = 8
# Only one handle per worker gets the larger list budget. SQLite owns the
# pages and invalidates them on writes. Never keep a database alive for it.
_list_connection_id: int | None = None
_LIST_HEADROOM = 1024**3


def prepare_list_query(db) -> None:
    """Set `SQLITE_MEMORY_HEADROOM` in Django settings to a function that returns spare bytes. With at least 1 GiB
    available, one pooled connection per process can use a 64 MiB page cache for repeated list queries. An
    explicit cache size takes precedence.

    ```python
    from django.db import connection
    from django_sqlite_backend.base import prepare_list_query

    prepare_list_query(connection)
    orders = list(Order.objects.order_by("-created_at")[:100])
    ```
    """
    global _list_connection_id
    # Django populates init_commands when the first connection opens.
    db.ensure_connection()
    if any("cache_size" in cmd.lower() for cmd in db.init_commands):
        return
    conn = db.connection
    if db._idle_pool_key is None or _list_connection_id is not None:
        return
    # Explicit budgets take precedence. Let one busy handle retain more
    # pages when the default cache would evict the start of a list.
    try:
        spare = _memory_headroom()
        if spare < _LIST_HEADROOM or conn.execute("PRAGMA cache_size").fetchone() != (-2000,):
            return
        with _IDLE_CONNECTIONS_LOCK:
            if _list_connection_id is None:
                conn.execute("PRAGMA cache_size = -65536").close()
                _list_connection_id = id(conn)
    except (OSError, sqlite3.Error):
        # The ordinary query works without the pager hint.
        return


def _database_file_identity(path: str) -> tuple[int, int] | None:
    # A pooled connection keeps its file open, so its inode cannot be reused:
    # a changed (dev, inode) reliably means the database file was replaced.
    try:
        stat = os.stat(path)
    except (OSError, TypeError, ValueError):
        return None
    return (stat.st_dev, stat.st_ino)


def close_idle_connections() -> None:
    """Close all idle SQLite connections held by this process before replacing a database file.

    Active connections stay open. The backend also closes idle connections before a fork and at program
    exit.
    """
    global _list_connection_id
    with _IDLE_CONNECTIONS_LOCK:
        idle = [conn for pool in _IDLE_CONNECTIONS.values() for _identity, conn in pool]
        if any(id(conn) == _list_connection_id for conn in idle):
            _list_connection_id = None
        _IDLE_CONNECTIONS.clear()
    for conn in idle:
        try:
            conn.close()
        except sqlite3.Error:
            pass


# Callers that close connections before forking expect none to stay open.
if hasattr(os, "register_at_fork"):
    os.register_at_fork(before=close_idle_connections)
atexit.register(close_idle_connections)


class DatabaseSchemaEditor(DjangoSQLiteSchemaEditor):
    # Scoped to this editor, never to a pooled connection or a later migration.
    checked_foreign_keys = False

    def __exit__(self, exc_type, exc_value, traceback):
        if not self.checked_foreign_keys:
            return super().__exit__(exc_type, exc_value, traceback)
        # The migration has checked all affected FKs. Django's SQLite editor
        # otherwise runs an additional database-wide foreign_key_check with
        # the writer locked. Keep the normal deferred SQL and atomic commit.
        try:
            return BaseDatabaseSchemaEditor.__exit__(self, exc_type, exc_value, traceback)
        finally:
            self.connection.enable_constraint_checking()


class DatabaseWrapper(DjangoSQLiteDatabaseWrapper):
    # Django’s entry point for the backend.
    #
    # Set the database `ENGINE` to `django_sqlite_backend` to reuse connections and retry locked statements in
    # autocommit mode.

    SchemaEditorClass = DatabaseSchemaEditor

    _idle_pool_key: tuple | None = None
    _connection_file_identity: tuple[int, int] | None = None

    def get_new_connection(self, conn_params):
        global _list_connection_id
        self._idle_pool_key = None
        self._connection_file_identity = None
        if not self.is_in_memory_db():
            key = (os.getpid(), self.alias, tuple(sorted(conn_params.items())), tuple(self.init_commands))
            identity = _database_file_identity(conn_params["database"])
            stale: list[sqlite3.Connection] = []
            conn = None
            with _IDLE_CONNECTIONS_LOCK:
                pool = _IDLE_CONNECTIONS.get(key) or []
                while pool:
                    pooled_identity, pooled_conn = pool.pop()
                    if identity is not None and pooled_identity == identity:
                        conn = pooled_conn
                        break
                    if id(pooled_conn) == _list_connection_id:
                        _list_connection_id = None
                    stale.append(pooled_conn)
            for stale_conn in stale:
                stale_conn.close()
            self._idle_pool_key = key
            if conn is not None:
                self._connection_file_identity = identity
                return conn
        conn = self.create_connection(conn_params)
        if self._idle_pool_key is not None:
            self._connection_file_identity = _database_file_identity(conn_params["database"])
        return conn

    def create_connection(self, conn_params):
        # Applications registering SQL functions need to do it once per
        # physical handle, even when that handle moves between threads.
        return super().get_new_connection(conn_params)

    def _close(self):
        global _list_connection_id
        conn = self.connection
        key = self._idle_pool_key
        if conn is not None and key is not None and key[0] == os.getpid() and not self.in_atomic_block:
            identity = _database_file_identity(self.settings_dict["NAME"])
            try:
                # The pathname may have been replaced while this request held
                # the old file open. Never label that handle with the new inode.
                reusable = identity is not None and identity == self._connection_file_identity and not conn.in_transaction
            except sqlite3.Error:
                reusable = False
            if reusable and identity is not None:
                # Shrinking every returning connection makes concurrent HTTP
                # requests repeatedly reread the same SQLite pages. Keep those
                # already-resident pages when host/cgroup RAM has headroom beyond
                # the host's reserve. Swap cannot make a hot read cache useful.
                spare = _memory_headroom()
                keep_pages = spare >= 128 * 1024 * 1024
                if id(conn) == _list_connection_id and spare < _LIST_HEADROOM:
                    # Closing releases the private cache and restores the
                    # default for subsequent checkouts without changing CLI settings.
                    _list_connection_id = None
                    return super()._close()
                previous = None
                with _IDLE_CONNECTIONS_LOCK:
                    pool = _IDLE_CONNECTIONS.setdefault(key, [])
                    if len(pool) < _MAX_IDLE_CONNECTIONS:
                        # Checkout pops the last entry. Keep the most recently
                        # used page cache there so sequential requests retain
                        # their existing cache, even after a concurrent burst.
                        warm = pool and id(pool[-1][1]) == _list_connection_id
                        if warm and spare >= _LIST_HEADROOM:
                            # A burst of small responses must not displace
                            # the warm handle from the next checkout.
                            pool.insert(-1, (identity, conn))
                        else:
                            if pool and (warm or not keep_pages):
                                previous = pool.pop()
                            pool.append((identity, conn))
                    else:
                        reusable = False
                if reusable:
                    if previous is not None:
                        # This handle is exclusively ours while outside the
                        # pool. Release its idle pages without serializing
                        # other requests on the pool lock or changing cache_size.
                        # Its registered functions/settings remain initialized.
                        previous_identity, previous_conn = previous
                        if id(previous_conn) == _list_connection_id:
                            _list_connection_id = None
                            previous_conn.close()
                            return None
                        try:
                            previous_conn.execute("PRAGMA shrink_memory").close()
                        except sqlite3.Error:
                            previous_conn.close()
                        else:
                            with _IDLE_CONNECTIONS_LOCK:
                                # An explicit drain/fork can clear the registry
                                # while pages are being freed. Never recreate it
                                # with a handle removed before that drain.
                                if _IDLE_CONNECTIONS.get(key) is pool and len(pool) < _MAX_IDLE_CONNECTIONS:
                                    pool.insert(0, (previous_identity, previous_conn))
                                    previous_conn = None
                            if previous_conn is not None:
                                previous_conn.close()
                    return None
        if id(conn) == _list_connection_id:
            _list_connection_id = None
        return super()._close()

    def create_cursor(self, name=None):
        cursor = self.connection.cursor(factory=SQLiteCursorWrapper)
        cursor.db_wrapper = self
        return cursor
