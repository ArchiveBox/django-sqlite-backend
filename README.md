# django-sqlite-backend

[![Tests](https://github.com/ArchiveBox/django-sqlite-backend/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/ArchiveBox/django-sqlite-backend/actions/workflows/tests.yml)
![Django 5.2+](https://img.shields.io/badge/Django-5.2%2B-0C4B33?logo=django&logoColor=white)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-306998?logo=python&logoColor=white)

🗄️ Reuse SQLite connections across Django request threads and retry individual statements when another writer holds the database lock.

Here a second process has an open write transaction. Django reports the blocked insert and the processes with the database open, then creates the group once the writer releases the lock.

![Django shell retrying a locked insert and creating the Editors group](docs/images/retry.png)

```sh
uv add git+https://github.com/ArchiveBox/django-sqlite-backend.git
```

```mermaid
flowchart LR
    A["Single write"] --> B{"Locked?"}
    B -->|No| C["Done"]
    B -->|Autocommit| D["Wait and retry within budget"]
    B -->|Inside transaction| E["Return error"]
```

Set the engine on your existing SQLite database in `settings.py`. These timings reproduce the one-second waits shown above.

```python
DATABASES["default"]["ENGINE"] = "django_sqlite_backend"
DATABASES["default"].setdefault("OPTIONS", {})["timeout"] = 1
SQLITE_LOCK_RETRY_INTERVAL = 1
```

SQLite waits for its own timeout on each attempt. By default the backend waits another 5 seconds between attempts and stops retrying when a lock error arrives after 60 seconds (`SQLITE_LOCK_RETRY_TIMEOUT`). Statements inside transactions and `executemany()` batches pass errors straight back to the caller.

Closing a clean file-backed connection returns it to the pool. The next request can reuse the same handle, even on a different thread. Each process keeps up to eight idle connections per database configuration.

![Django shell confirming that the next query reused the original SQLite connection](docs/images/reuse.png)

Call `django_sqlite_backend.base.close_idle_connections()` to drain the pool. To let one connection retain a larger page cache for list views, set `SQLITE_MEMORY_HEADROOM` to a callable returning spare bytes and call `django_sqlite_backend.base.prepare_list_query(connection)` before the query. Explicit cache sizes take precedence.
