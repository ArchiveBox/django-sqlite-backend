"""### `DATABASES["default"]["ENGINE"]`

Set the engine to `django_sqlite_backend` to use the [SQLite backend](django_sqlite_backend/base.py).
Django opens a connection when a request needs the database. Closing an eligible connection
returns it to the process’s pool for reuse by a later request.

When another writer holds a lock, the backend can retry the blocked operation. The application
still decides when to commit or roll back each transaction.

### SQLite lock settings

After SQLite’s own timeout, the backend uses `SQLITE_LOCK_RETRY_TIMEOUT` (60 seconds)
and `SQLITE_LOCK_RETRY_INTERVAL` (5 seconds) to control how long to retry and how often.
Set these values in Django settings before workers open their connections.
"""
