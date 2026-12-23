"""Shared identity lookup and privacy-preserving preflight.

Database normalization (LOWER(TRIM(...))) is authoritative for login keys.
Do not select an arbitrary account from ambiguous legacy data.
"""
from django.db import connections
from django.db.models import Value
from django.db.models.functions import Lower, Trim

from core_app.models import IdentityKey

MAX_IDENTIFIER = 254
MAX_PASSWORD = 4096


def identity_key(value):
    return Lower(Trim(Value(value)))


def identity_conflict(value, *, user_id=None):
    if not value or not value.strip():
        return False
    keys = IdentityKey.objects.filter(key=identity_key(value))
    if user_id is not None:
        keys = keys.exclude(user_id=user_id)
    return keys.exists()


def identity_preflight(using="default"):
    # Count conflicts by distinct owner, not repeated username/email of one owner.
    with connections[using].cursor() as cursor:
        cursor.execute("""
            WITH claims AS (
                SELECT id, LOWER(TRIM(username)) AS identity_key FROM auth_user
                UNION
                SELECT id, LOWER(TRIM(email)) FROM auth_user WHERE TRIM(email) <> ''
            ), conflicts AS (
                SELECT identity_key FROM claims GROUP BY identity_key
                HAVING COUNT(*) > 1
            )
            SELECT (SELECT COUNT(*) FROM conflicts),
                   (SELECT COUNT(DISTINCT id) FROM claims JOIN conflicts USING (identity_key)),
                   (SELECT COUNT(*) FROM auth_user WHERE TRIM(username) = '')
        """)
        return tuple(cursor.fetchone())


def identity_conflict_accounts(using="default"):
    """Return local remediation groups as numeric IDs, never identifier strings."""
    with connections[using].cursor() as cursor:
        cursor.execute("""
            WITH claims AS (
                SELECT id, LOWER(TRIM(username)) AS identity_key FROM auth_user
                UNION
                SELECT id, LOWER(TRIM(email)) FROM auth_user WHERE TRIM(email) <> ''
            ), conflicts AS (
                SELECT identity_key FROM claims GROUP BY identity_key HAVING COUNT(*) > 1
            )
            SELECT identity_key, id FROM claims JOIN conflicts USING (identity_key)
            ORDER BY identity_key, id
        """)
        from itertools import groupby
        groups = [tuple(row[1] for row in rows) for _, rows in groupby(cursor.fetchall(), key=lambda row: row[0])]
        cursor.execute("SELECT id FROM auth_user WHERE TRIM(username) = '' ORDER BY id")
        blanks = tuple(row[0] for row in cursor.fetchall())
    return groups, blanks
