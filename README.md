# django-sqlite-backend

[![Tests](https://github.com/ArchiveBox/django-sqlite-backend/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/ArchiveBox/django-sqlite-backend/actions/workflows/tests.yml)
![Django 5.2+](https://img.shields.io/badge/Django-5.2%2B-0C4B33?logo=django&logoColor=white)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-306998?logo=python&logoColor=white)

🗄️ **Keep Django requests moving when several processes use the same SQLite file.** SQLite allows one writer at a time. A background import can hold the database long enough for a staff member’s edit to hit a lock.

- **Wait for a short write to finish.** Retry a single statement in autocommit mode on a configurable schedule.
- **Investigate a persistent lock.** See the operation, retry count, elapsed time and local processes with the database or its journal files open. Query values stay private.
- **Reuse connections across requests.** Keep initialized connections available to other threads in the same process and discard stale ones when the database file changes.
- **Speed up repeated lists.** Allocate a larger page cache when memory is available and refresh query planner statistics during idle time.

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

Each process keeps up to eight idle connections per database configuration. A new request can reuse a connection even if it runs on another thread.

![Django shell confirming that the next query reused the original SQLite connection](https://raw.githubusercontent.com/ArchiveBox/django-sqlite-backend/main/docs/images/reuse.png)

When a backup replaces the database file, the next request opens the replacement. You can also release idle connections explicitly before a restore.

![Reading the saved group using a new SQLite connection](https://raw.githubusercontent.com/ArchiveBox/django-sqlite-backend/main/docs/images/reopen.png)

[ArchiveBox database maintenance](https://github.com/ArchiveBox/ArchiveBox/blob/dev/archivebox/misc/db.py) · [Django lock errors](https://docs.djangoproject.com/en/5.2/ref/databases/#database-is-locked-errors) · [SQLite transactions](https://github.com/anze3db/django-sqlite-dblock) · django-db-connection-pool ([PyPI](https://pypi.org/project/django-db-connection-pool/), [GitHub](https://github.com/altairbow/django-db-connection-pool))

## API Reference

[`DATABASES["default"]["ENGINE"]`](#databasesdefaultengine) · [SQLite lock settings](#sqlite-lock-settings) · [`run_db_optimize`](#run_db_optimize) · [`prepare_list_query`](#prepare_list_query) · [`close_idle_connections`](#close_idle_connections)

### `DATABASES["default"]["ENGINE"]`

Set the engine to `django_sqlite_backend` to use the [SQLite backend](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py).
Django opens a connection when a request needs the database. Closing an eligible connection
returns it to the process’s pool for reuse by a later request.

### SQLite lock settings

- `SQLITE_LOCK_RETRY_INTERVAL` controls the pause between attempts. The default is 5 seconds.
- `SQLITE_LOCK_RETRY_TIMEOUT` controls when to stop retrying and raise the lock error. The default is 60 seconds.
- For a transaction that reads and then writes, [`sqlite_immediate_transaction_mode`](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py#L92) requests the write lock at the start of `transaction.atomic()`.

```python
from django.db import transaction
from django_sqlite_backend.base import sqlite_immediate_transaction_mode

with sqlite_immediate_transaction_mode("default"), transaction.atomic():
    order = Order.objects.get(pk=order_id)
    if order.status == "pending":
        order.status = "confirmed"
        order.save(update_fields=["status"])
```

### `run_db_optimize`

[`from django_sqlite_backend.base import run_db_optimize`](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py#L112)

Call during idle time to let SQLite refresh stale query planner statistics on the default database.

```python
from django_sqlite_backend.base import run_db_optimize

run_db_optimize()
```

### `prepare_list_query`

[`from django_sqlite_backend.base import prepare_list_query`](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py#L262)

Set `SQLITE_MEMORY_HEADROOM` in Django settings to a function that returns spare bytes. With at least 1 GiB available, one pooled connection per process can use a 64 MiB page cache for repeated list queries. An explicit cache size takes precedence.

```python
from django.db import connection
from django_sqlite_backend.base import prepare_list_query

prepare_list_query(connection)
orders = list(Order.objects.order_by("-created_at")[:100])
```

### `close_idle_connections`

[`from django_sqlite_backend.base import close_idle_connections`](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py#L301)

Close all idle SQLite connections held by this process before replacing a database file.

Active connections stay open. The backend also closes idle connections before a fork and at program
exit.

`close_idle_connections() -> None`
