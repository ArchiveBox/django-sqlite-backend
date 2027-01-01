"""### `DATABASES["default"]["ENGINE"]`

Set the engine to `django_sqlite_backend` to use the [SQLite backend](django_sqlite_backend/base.py).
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
"""
