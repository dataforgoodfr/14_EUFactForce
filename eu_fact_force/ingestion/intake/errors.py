"""Errors shared by the intake clients and the ingestion pipeline."""


class SourceUnavailableError(Exception):
    """A source was unreachable or too slow (timeout, connection error, 429 or 5xx).

    Treated as "try later": the affected run ends ``waiting``, never ``failed``.
    """


def raise_if_unavailable(source: str, status_code: int) -> None:
    """HTTP 429 and 5xx mean the source is overloaded or down: try again later."""
    if status_code == 429 or status_code >= 500:
        raise SourceUnavailableError(f"{source} returned HTTP {status_code}")
