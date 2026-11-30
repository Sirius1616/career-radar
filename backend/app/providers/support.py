"""Explicit support status for ATS providers without a safe public feed client."""

from typing import Final

UNSUPPORTED_PROVIDERS: Final[dict[str, str]] = {
    "WORKDAY": (
        "Workday public feeds require tenant-specific CXS endpoints; "
        "detection cannot reliably resolve the tenant, so no feed is fetched."
    ),
}


def unsupported_reason(provider: str | None) -> str | None:
    return UNSUPPORTED_PROVIDERS.get(provider or "")
