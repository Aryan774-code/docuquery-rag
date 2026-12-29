"""Checks on the addresses docuquery is told to send requests to."""

from __future__ import annotations

from urllib.parse import urlsplit


def check_http_url(url: str, what: str) -> str:
    """Return ``url`` if it is a plain ``http`` or ``https`` address, else raise ``ValueError``.

    An address with a user name or password in it is refused, because such an
    address ends up in error messages.
    """
    try:
        parts = urlsplit(url.strip())
        host, has_login = parts.hostname, bool(parts.username or parts.password)
        _ = parts.port  # raises ValueError for a port that is not a number
    except ValueError as exc:
        raise ValueError(f"{what} is not a valid address") from exc
    if parts.scheme not in ("http", "https") or not host:
        raise ValueError(f"{what} must be an http:// or https:// address")
    if has_login:
        raise ValueError(f"{what} must not contain a user name or password")
    return url.strip()
