"""Explicit synthetic fault injection for integrity-command tests only."""
from contextlib import contextmanager
from django.db import connection


@contextmanager
def synthetic_order_drift(kind):
    table, trigger = {
        "order": ("core_app_order", "md4_order_lifecycle"),
        "line": ("core_app_orderitem", "md4_order_line_terms"),
    }[kind]
    if connection.vendor != "postgresql":
        yield
        return
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cursor.execute(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}")
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}")
            cursor.execute("SET CONSTRAINTS ALL DEFERRED")
