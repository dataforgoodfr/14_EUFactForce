"""Tests for the per-DOI advisory lock that proves nothing is working on a run (KTD6)."""

import psycopg
import pytest
from django.db import connection

from eu_fact_force.ingestion.locks import IngestionInProgressError, doi_lock, lock_key


def _second_connection():
    settings = connection.settings_dict
    return psycopg.connect(
        dbname=settings["NAME"],
        user=settings["USER"],
        password=settings["PASSWORD"],
        host=settings["HOST"],
        port=settings["PORT"],
        autocommit=True,
    )


def _try_lock(conn, key: int) -> bool:
    return conn.execute("SELECT pg_try_advisory_lock(%s)", [key]).fetchone()[0]


def _unlock(conn, key: int) -> None:
    conn.execute("SELECT pg_advisory_unlock(%s)", [key])










@pytest.mark.django_db(transaction=True)
def test_covers_ae2_lock_held_elsewhere_raises_in_progress():
    other = _second_connection()
    key = lock_key("10.1234/busy")
    try:
        assert _try_lock(other, key) is True
        with pytest.raises(IngestionInProgressError):
            with doi_lock("10.1234/busy"):
                pytest.fail("the body must not run while another connection holds the lock")
    finally:
        _unlock(other, key)
        other.close()




