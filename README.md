# django-sqlite-backend

[![Tests](https://github.com/ArchiveBox/django-sqlite-backend/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/ArchiveBox/django-sqlite-backend/actions/workflows/tests.yml)
![Django 5.2+](https://img.shields.io/badge/Django-5.2%2B-0C4B33?logo=django&logoColor=white)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-306998?logo=python&logoColor=white)

🗄️ **Reduce “database is locked” errors in Django apps that use SQLite.**

- Retry writes blocked by another operation.
- See which programs have the database open.
- Reuse database connections and cache frequently read data.
- Reconnect after restoring a backup.

![Django shell retrying a locked insert and creating the Editors group](https://raw.githubusercontent.com/ArchiveBox/django-sqlite-backend/main/docs/images/retry.png)

1. **Install**

   ```sh
   uv add git+https://github.com/ArchiveBox/django-sqlite-backend.git
   ```

2. **`settings.py`** · Existing SQLite database

   ```python
   DATABASES["default"]["ENGINE"] = "django_sqlite_backend"
   ```

3. **Optional retry settings** · Defaults in seconds

   ```python
   SQLITE_LOCK_RETRY_INTERVAL = 5
   SQLITE_LOCK_RETRY_TIMEOUT = 60
   ```

| Operation | How the backend handles a lock |
|---|---|
| Single statement in autocommit mode | Waits for SQLite’s own timeout, then retries within the configured time budget |
| Explicit transaction or `executemany()` batch | Returns the error to the caller so earlier writes stay under the caller’s control |
| Repeatable maintenance operation | `retry_sqlite_locks` can restart the whole operation with fresh connections |

```mermaid
flowchart LR
    A["Single write"] --> B{"Locked?"}
    B -->|No| C["Done"]
    B -->|Autocommit| D["Wait and retry"]
    B -->|Inside transaction| E["Return error"]
```

![Django shell confirming that the next query reused the original SQLite connection](https://raw.githubusercontent.com/ArchiveBox/django-sqlite-backend/main/docs/images/reuse.png)

Use `close_idle_connections()` before restoring a backup.

![Reading the saved group using a new SQLite connection](https://raw.githubusercontent.com/ArchiveBox/django-sqlite-backend/main/docs/images/reopen.png)

[ArchiveBox database maintenance](https://github.com/ArchiveBox/ArchiveBox/blob/dev/archivebox/misc/db.py) · [Django lock errors](https://docs.djangoproject.com/en/5.2/ref/databases/#database-is-locked-errors) · [SQLite transactions](https://github.com/anze3db/django-sqlite-dblock) · django-db-connection-pool ([PyPI](https://pypi.org/project/django-db-connection-pool/), [GitHub](https://github.com/altairbow/django-db-connection-pool))

## API Reference

[`DATABASES["default"]["ENGINE"]`](#databasesdefaultengine) · [SQLite lock settings](#sqlite-lock-settings) · [`sqlite_lock_holders`](#sqlite_lock_holders) · [`log_sqlite_lock_holders`](#log_sqlite_lock_holders) · [`sqlite_lock_error`](#sqlite_lock_error) · [`sqlite_immediate_transaction_mode`](#sqlite_immediate_transaction_mode) · [`run_db_optimize`](#run_db_optimize) · [`retry_sqlite_locks`](#retry_sqlite_locks) · [`SQLiteCursorWrapper`](#sqlitecursorwrapper) · [`prepare_list_query`](#prepare_list_query) · [`close_idle_connections`](#close_idle_connections) · [`DatabaseSchemaEditor`](#databaseschemaeditor) · [`DatabaseWrapper`](#databasewrapper)

### `DATABASES["default"]["ENGINE"]`

Set the engine to `django_sqlite_backend` to use the [SQLite backend](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py).
Django opens a connection when a request needs the database. Closing an eligible connection
returns it to the process’s pool for reuse by a later request.

### SQLite lock settings

- `SQLITE_LOCK_RETRY_INTERVAL` controls the pause between attempts. The default is 5 seconds.
- `SQLITE_LOCK_RETRY_TIMEOUT` controls when to stop retrying and raise the lock error. The default is 60 seconds.
- For a transaction that reads and then writes, `sqlite_immediate_transaction_mode` requests the write lock
  at the start of `transaction.atomic()`.

```python
from django.db import transaction
from django_sqlite_backend.base import sqlite_immediate_transaction_mode

with sqlite_immediate_transaction_mode("default"), transaction.atomic():
    order = Order.objects.get(pk=order_id)
    if order.status == "pending":
        order.status = "confirmed"
        order.save(update_fields=["status"])
```

### `sqlite_lock_holders`

[`from django_sqlite_backend.base import sqlite_lock_holders`](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py#L37)

```python
def sqlite_lock_holders(db_path: Path) -> list[str]: ...
```

List visible local processes with the database or its journal files open.

An open file alone does not identify which process holds a write lock.

### `log_sqlite_lock_holders`

[`from django_sqlite_backend.base import log_sqlite_lock_holders`](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py#L70)

```python
def log_sqlite_lock_holders(console: Console, *, db_path: Path, limit: int = 8) -> None: ...
```

### `sqlite_lock_error`

[`from django_sqlite_backend.base import sqlite_lock_error`](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py#L82)

```python
def sqlite_lock_error(error: BaseException) -> bool: ...
```

Return `True` for a Django or SQLite operational error reporting a locked database or table.

### `sqlite_immediate_transaction_mode`

[`from django_sqlite_backend.base import sqlite_immediate_transaction_mode`](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py#L93)

```python
@contextmanager
def sqlite_immediate_transaction_mode(using: str): ...
```

Use `BEGIN IMMEDIATE` for SQLite transactions started inside this block.

Enter this context before `transaction.atomic()` to reserve the writer at the start of the transaction.

### `run_db_optimize`

[`from django_sqlite_backend.base import run_db_optimize`](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py#L114)

```python
def run_db_optimize() -> None: ...
```

Call during idle time to let SQLite refresh stale query planner statistics on the default database.

```python
from django_sqlite_backend.base import run_db_optimize

run_db_optimize()
```

### `retry_sqlite_locks`

[`from django_sqlite_backend.base import retry_sqlite_locks`](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py#L136)

```python
def retry_sqlite_locks(action: Callable[[], Any], *, label: str, stderr: TextIO | None = None) -> Any: ...
```

Run `action()` and return its result.

On a lock error, close database connections and retry the entire operation. Only use this for work that
can safely run again. The label appears in retry messages.

### `SQLiteCursorWrapper`

[`from django_sqlite_backend.base import SQLiteCursorWrapper`](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py#L231)

```python
class SQLiteCursorWrapper(DjangoSQLiteCursorWrapper):
    def execute(self, query, params=None): ...

    def executemany(self, query, param_list): ...
```

### `prepare_list_query`

[`from django_sqlite_backend.base import prepare_list_query`](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py#L272)

```python
def prepare_list_query(db) -> None: ...
```

Set `SQLITE_MEMORY_HEADROOM` in Django settings to a function that returns spare bytes. With at least 1 GiB
available, one pooled connection per process can use a 64 MiB page cache for repeated list queries. An
explicit cache size takes precedence.

```python
from django.db import connection
from django_sqlite_backend.base import prepare_list_query

prepare_list_query(connection)
orders = list(Order.objects.order_by("-created_at")[:100])
```

### `close_idle_connections`

[`from django_sqlite_backend.base import close_idle_connections`](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py#L318)

```python
def close_idle_connections() -> None: ...
```

Close all idle SQLite connections held by this process before replacing a database file.

Active connections stay open. The backend also closes idle connections before a fork and at program
exit.

### `DatabaseSchemaEditor`

[`from django_sqlite_backend.base import DatabaseSchemaEditor`](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py#L343)

```python
class DatabaseSchemaEditor(DjangoSQLiteSchemaEditor): ...
```

### `DatabaseWrapper`

[`from django_sqlite_backend.base import DatabaseWrapper`](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py#L359)

```python
class DatabaseWrapper(DjangoSQLiteDatabaseWrapper):
    def get_new_connection(self, conn_params): ...

    def create_connection(self, conn_params): ...

    def create_cursor(self, name=None): ...
```
