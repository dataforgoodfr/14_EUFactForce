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


def test_lock_key_is_a_signed_64_bit_integer():
    key = lock_key("10.1234/example")
    assert -(2**63) <= key < 2**63


def test_lock_key_ignores_letter_case_and_surrounding_whitespace():
    assert lock_key("10.1234/CaseTest") == lock_key(" 10.1234/casetest ")


def test_lock_key_differs_between_dois():
    assert lock_key("10.1234/a") != lock_key("10.1234/b")


@pytest.mark.django_db(transaction=True)
def test_lock_is_held_while_inside_and_released_after():
    other = _second_connection()
    key = lock_key("10.1234/held")
    try:
        with doi_lock("10.1234/held"):
            assert _try_lock(other, key) is False
        assert _try_lock(other, key) is True
        _unlock(other, key)
    finally:
        other.close()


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


@pytest.mark.django_db(transaction=True)
def test_lock_is_released_when_the_body_raises():
    other = _second_connection()
    key = lock_key("10.1234/boom")
    try:
        with pytest.raises(RuntimeError):
            with doi_lock("10.1234/boom"):
                raise RuntimeError("boom")
        assert _try_lock(other, key) is True
        _unlock(other, key)
    finally:
        other.close()


@pytest.mark.django_db(transaction=True)
def test_locks_on_different_dois_do_not_block_each_other():
    other = _second_connection()
    try:
        assert _try_lock(other, lock_key("10.1234/other")) is True
        with doi_lock("10.1234/mine"):
            pass
    finally:
        _unlock(other, lock_key("10.1234/other"))
        other.close()
