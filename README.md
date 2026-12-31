# django-sqlite-backend

[![Tests](https://github.com/ArchiveBox/django-sqlite-backend/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/ArchiveBox/django-sqlite-backend/actions/workflows/tests.yml)
![Django 5.2+](https://img.shields.io/badge/Django-5.2%2B-0C4B33?logo=django&logoColor=white)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-306998?logo=python&logoColor=white)

🗄️ A Django database backend that retries queries blocked by SQLite locks and reuses connections across requests.

SQLite allows one writer at a time. When its built-in timeout expires, this backend logs the waiting statement and lists processes with the database file open.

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

- **Autocommit** retries a single locked statement. Each attempt also uses SQLite’s own timeout.
- **Transactions and `executemany()` batches** return the error to the caller. Replaying a partially completed batch could duplicate writes.

```mermaid
flowchart LR
    A["Single write"] --> B{"Locked?"}
    B -->|No| C["Done"]
    B -->|Autocommit| D["Wait and retry within budget"]
    B -->|Inside transaction| E["Return error"]
```

Each process keeps up to eight idle connections per database configuration. A new request can reuse a connection even if it runs on another thread.

![Django shell confirming that the next query reused the original SQLite connection](https://raw.githubusercontent.com/ArchiveBox/django-sqlite-backend/main/docs/images/reuse.png)

- `django_sqlite_backend.base.run_db_optimize()` lets SQLite refresh stale query planner statistics during idle time.
- `django_sqlite_backend.base.close_idle_connections()` closes pooled connections.
- `SQLITE_MEMORY_HEADROOM` accepts a function returning spare bytes. `django_sqlite_backend.base.prepare_list_query(connection)` uses that budget for a larger page cache unless a cache size is already set.

![Reading the saved group using a new SQLite connection](https://raw.githubusercontent.com/ArchiveBox/django-sqlite-backend/main/docs/images/reopen.png)

[Django lock errors](https://docs.djangoproject.com/en/5.2/ref/databases/#database-is-locked-errors) · [SQLite transactions](https://github.com/anze3db/django-sqlite-dblock) · django-db-connection-pool ([PyPI](https://pypi.org/project/django-db-connection-pool/), [GitHub](https://github.com/altairbow/django-db-connection-pool))

## API Reference

[`DATABASES["default"]["ENGINE"]`](#databasesdefaultengine) · [SQLite lock settings](#sqlite-lock-settings) · [`run_db_optimize`](#run_db_optimize) · [`prepare_list_query`](#prepare_list_query) · [`close_idle_connections`](#close_idle_connections)

### `DATABASES["default"]["ENGINE"]`

Set the engine to `django_sqlite_backend` to use the [SQLite backend](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py).
Django opens a connection when a request needs the database. Closing an eligible connection
returns it to the process’s pool for reuse by a later request.

When another writer holds a lock, the backend can retry the blocked operation. The application
still decides when to commit or roll back each transaction.

### SQLite lock settings

After SQLite’s own timeout, the backend uses `SQLITE_LOCK_RETRY_TIMEOUT` (60 seconds)
and `SQLITE_LOCK_RETRY_INTERVAL` (5 seconds) to control how long to retry and how often.
Set these values in Django settings before workers open their connections.

### `run_db_optimize`

[`from django_sqlite_backend.base import run_db_optimize`](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py#L112)

Call during idle time to let SQLite refresh stale query planner statistics on the default database.

`run_db_optimize() -> None`

### `prepare_list_query`

[`from django_sqlite_backend.base import prepare_list_query`](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py#L262)

Call before a large list query with Django’s database connection.

If `SQLITE_MEMORY_HEADROOM` reports enough spare memory, one pooled connection keeps a larger page cache
for later queries. An explicit cache size takes precedence.

`prepare_list_query(db) -> None`

### `close_idle_connections`

[`from django_sqlite_backend.base import close_idle_connections`](https://github.com/ArchiveBox/django-sqlite-backend/blob/main/django_sqlite_backend/base.py#L301)

Close all idle SQLite connections held by this process before replacing a database file.

Active connections stay open. The backend also closes idle connections before a fork and at program
exit.

`close_idle_connections() -> None`
