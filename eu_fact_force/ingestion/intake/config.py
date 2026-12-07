"""Environment-driven settings shared by the intake clients."""

import os

TOOL_NAME = "eu-fact-force"


def contact_email() -> str | None:
    """Optional contact address sent to NCBI and OpenAlex; never hardcoded, omitted when unset."""
    value = os.environ.get("CONTACT_EMAIL", "").strip()
    return value or None
