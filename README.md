# django-sqlite-backend

[![Tests](https://github.com/ArchiveBox/django-sqlite-backend/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/ArchiveBox/django-sqlite-backend/actions/workflows/tests.yml)
![Django 5.2+](https://img.shields.io/badge/Django-5.2%2B-0C4B33?logo=django&logoColor=white)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-306998?logo=python&logoColor=white)

🗄️ SQLite stores a database in a file. Only one process can write to it at a time. If you save an **Editors** group while another process is updating records, Django may report `database is locked`.

For occasional conflicts, increasing SQLite’s built-in timeout may be enough. This Django database backend also shows you which statement is waiting, lists processes that have the file open and retries an individual statement when Django can safely run it again.

In this Django shell session, the insert succeeds as soon as the other writer finishes.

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

In autocommit mode, Django saves each change separately. SQLite waits for its own timeout on each attempt. By default the backend waits another 5 seconds between attempts and stops retrying when a lock error arrives after 60 seconds (`SQLITE_LOCK_RETRY_TIMEOUT`). Statements inside transactions and `executemany()` batches pass errors straight back to the caller.

Opening a new database connection for every web request also takes time. The backend keeps a pool of clean, idle connections to the database file. The next request can reuse the same handle, even on a different thread. Each process keeps up to eight idle connections per database configuration.

![Django shell confirming that the next query reused the original SQLite connection](docs/images/reuse.png)

Call `django_sqlite_backend.base.close_idle_connections()` to close all idle connections. Here a fresh connection finds exactly one **Editors** group after the retry.

![Reading the saved group using a new SQLite connection](docs/images/reopen.png)

To let one connection retain a larger page cache for list views, set `SQLITE_MEMORY_HEADROOM` to a callable returning spare bytes and call `django_sqlite_backend.base.prepare_list_query(connection)` before the query. Explicit cache sizes take precedence.

Read [Django’s guidance on lock errors](https://docs.djangoproject.com/en/5.2/ref/databases/#database-is-locked-errors) and [a worked example with transactions](https://github.com/anze3db/django-sqlite-dblock). [ArchiveBox’s SQLite backend](https://github.com/ArchiveBox/ArchiveBox/blob/dev/archivebox/core/sqlite_backend/base.py) adds search functions. For connection pooling on other databases, see django-db-connection-pool ([PyPI](https://pypi.org/project/django-db-connection-pool/), [GitHub](https://github.com/altairbow/django-db-connection-pool)).
