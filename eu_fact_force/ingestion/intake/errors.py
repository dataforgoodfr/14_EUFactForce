"""Errors shared by the intake clients and the ingestion pipeline."""


class SourceUnavailableError(Exception):
    """A source was unreachable or too slow (timeout, connection error, 429 or 5xx).

    Treated as "try later": the affected run ends ``waiting``, never ``failed``.
    """
