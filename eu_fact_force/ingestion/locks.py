"""Per-DOI advisory lock: proves whether anything is still working on an ingestion run.

A Postgres session-level lock is held by the process for the length of a run and is
released automatically when that process or its database connection dies, which a
"last updated" timestamp cannot show (a long parse updates nothing for minutes).
It needs a direct database connection; a transaction-level pooler would drop it.
"""

import hashlib
import logging
from contextlib import contextmanager

from django.db import Error as DatabaseError
from django.db import connection

logger = logging.getLogger(__name__)


class IngestionInProgressError(Exception):
    """Another process holds the lock for this DOI, so a run is genuinely in progress."""


def lock_key(doi: str) -> int:
    """First 8 bytes of the SHA-256 of the lowercased DOI, as a signed 64-bit integer."""
    digest = hashlib.sha256(doi.strip().lower().encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


@contextmanager
def doi_lock(doi: str):
    key = lock_key(doi)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [key])
        acquired = cursor.fetchone()[0]
    if not acquired:
        raise IngestionInProgressError(f"DOI '{doi}' is being ingested right now.")
    try:
        yield
    finally:
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s)", [key])
        except DatabaseError:
            logger.warning("Could not release the lock for DOI %s; it ends with the connection.", doi)
