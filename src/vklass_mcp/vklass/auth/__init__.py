"""Interactive authentication adapters, selected by municipality."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

import aiohttp

from . import botkyrka, goteborg
from .goteborg import BankIDLoginError, authenticate

QRCallback = Callable[[str], Awaitable[None]]
Authenticator = Callable[[aiohttp.ClientSession, QRCallback, int], Awaitable[None]]

# One entry per supported municipality. Each adapter keeps its own strict host
# allow-list and receives the configured ``organisation_id``.
AUTHENTICATORS: dict[str, Authenticator] = {
    "goteborg": goteborg.authenticate,
    "botkyrka": botkyrka.authenticate,
}


def get_authenticator(municipality: str) -> Authenticator:
    """Return the authentication adapter for ``municipality``."""

    try:
        return AUTHENTICATORS[municipality]
    except KeyError:
        supported = ", ".join(sorted(AUTHENTICATORS))
        raise ValueError(
            f"unsupported municipality {municipality!r}; supported: {supported}"
        ) from None


__all__ = [
    "AUTHENTICATORS",
    "Authenticator",
    "BankIDLoginError",
    "authenticate",
    "get_authenticator",
]
