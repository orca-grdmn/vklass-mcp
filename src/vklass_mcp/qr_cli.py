"""Headless BankID login: drive the OAuth authorization page from a terminal.

Usage: ``vklass-mcp qr '<authorization URL printed by the MCP client>'``

The command opens the authorization URL, starts BankID, redraws the rotating QR code
in the terminal, asks for consent, and finally delivers the OAuth redirect to the
client's ``localhost`` callback when the client runs on the same machine. It only
talks to the server named in the authorization URL and to a loopback callback. The
QR code is drawn on screen only; nothing is logged.
"""

from __future__ import annotations

import http.client
import json
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any, TextIO
from urllib.parse import urljoin, urlparse

_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
_CLEAR = "\x1b[H\x1b[2J"


class LoginError(RuntimeError):
    """The terminal login could not continue."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


Opener = Any  # urllib.request.OpenerDirector, or a test double with .open()


def main(argv: list[str]) -> int:
    if not argv or argv[0] in {"-h", "--help"}:
        print("usage: vklass-mcp qr '<authorization URL from your MCP client>'", file=sys.stderr)
        return 2
    try:
        return run(clean_url(argv))
    except LoginError as error:
        print(f"\nLogin failed: {error}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as error:
        print(f"\nLogin failed: could not talk to the server ({error})", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130


def clean_url(parts: list[str]) -> str:
    """Rejoin a URL that terminal wrapping split with spaces or newlines.

    A valid URL never contains raw whitespace, so all of it is removed.
    """

    return "".join("".join(parts).split())


def run(
    authorize_url: str,
    *,
    out: TextIO = sys.stdout,
    ask: Callable[[str], str] = input,
    opener: Opener | None = None,
    sleep: Callable[[float], None] = time.sleep,
    max_polls: int = 600,
) -> int:
    parsed = urlparse(authorize_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise LoginError("expected the full http(s) authorization URL")
    if not parsed.path.endswith("/authorize"):
        raise LoginError("the URL does not point at an /authorize endpoint")
    origin = f"{parsed.scheme}://{parsed.netloc}"
    opener = opener or urllib.request.build_opener(_NoRedirect)

    flow_url = _open_flow(opener, authorize_url, origin)
    _post(opener, f"{flow_url}/start", origin)

    shown_revision: Any = None
    status: dict[str, Any] = {}
    for _ in range(max_polls):
        status = _get_json(opener, f"{flow_url}/status")
        state = status.get("status")
        if status.get("qr_available") and status.get("qr_revision") != shown_revision:
            shown_revision = status.get("qr_revision")
            art = _get_text(opener, f"{flow_url}/qr.txt")
            out.write(f"{_CLEAR}{art}\nScan with the BankID app on your phone and approve.\n")
            out.flush()
        if state == "consent":
            break
        if state in {"error", "expired", "denied"}:
            raise LoginError(str(status.get("message") or state))
        if state == "queued" and shown_revision is None:
            out.write("Waiting for a BankID login slot...\n")
            out.flush()
        sleep(1)
    else:
        raise LoginError("timed out waiting for BankID")

    out.write(f"{_CLEAR}{status.get('message', '')}\n")
    answer = ask("Authorize this MCP client? [y/N] ").strip().lower()
    action = "approve" if answer in {"y", "yes", "j", "ja"} else "deny"
    result = _post(opener, f"{flow_url}/{action}", origin)
    redirect_url = str(result.get("redirect_url") or "")
    if not redirect_url:
        raise LoginError("the server returned no redirect for the client")

    redirect = urlparse(redirect_url)
    if redirect.scheme == "http" and redirect.hostname in _LOOPBACK_HOSTS:
        _deliver(opener, redirect_url)
        out.write(
            "Authorized. The MCP client has been notified.\n"
            if action == "approve"
            else "Denied. The MCP client has been notified.\n"
        )
        return 0 if action == "approve" else 1
    out.write("Open this address where the MCP client runs to finish:\n")
    out.write(f"{redirect_url}\n")
    return 0 if action == "approve" else 1


def _open_flow(opener: Opener, authorize_url: str, origin: str) -> str:
    try:
        response = opener.open(authorize_url)
        status, location = response.status, response.headers.get("Location")
    except urllib.error.HTTPError as error:
        status, location = error.code, error.headers.get("Location")
    if status not in (301, 302, 303, 307) or not location:
        raise LoginError(f"authorization endpoint answered HTTP {status} without a redirect")
    flow_url = urljoin(authorize_url, location)
    flow = urlparse(flow_url)
    if f"{flow.scheme}://{flow.netloc}" != origin or not flow.path.startswith("/auth/vklass/"):
        raise LoginError("authorization redirected somewhere unexpected")
    if "error=" in flow.query:
        raise LoginError("the server rejected the authorization request")
    return f"{origin}{flow.path.rstrip('/')}"


def _post(opener: Opener, url: str, origin: str) -> dict[str, Any]:
    request = urllib.request.Request(  # noqa: S310 - scheme checked in run()
        url,
        data=b"",
        method="POST",
        headers={"X-Vklass-OAuth": "1", "Origin": origin},
    )
    return _json_response(opener, request)


def _get_json(opener: Opener, url: str) -> dict[str, Any]:
    return _json_response(opener, urllib.request.Request(url))  # noqa: S310


def _json_response(opener: Opener, request: urllib.request.Request) -> dict[str, Any]:
    try:
        with opener.open(request) as response:
            body = response.read()
    except urllib.error.HTTPError as error:
        body = error.read()
        try:
            message = json.loads(body).get("error") or json.loads(body).get("message")
        except (ValueError, AttributeError):
            message = None
        if error.code == 410:
            raise LoginError(message or "the authorization request expired") from None
        raise LoginError(message or f"server answered HTTP {error.code}") from None
    try:
        data = json.loads(body)
    except ValueError as error:
        raise LoginError("server answered with something other than JSON") from error
    if not isinstance(data, dict):
        raise LoginError("server answered with unexpected JSON")
    return data


def _get_text(opener: Opener, url: str) -> str:
    try:
        with opener.open(urllib.request.Request(url)) as response:  # noqa: S310
            return str(response.read().decode("utf-8"))
    except urllib.error.HTTPError:
        return "(QR code not available yet)\n"


def _deliver(opener: Opener, redirect_url: str) -> None:
    try:
        with opener.open(urllib.request.Request(redirect_url)) as response:  # noqa: S310
            response.read()
    except urllib.error.HTTPError:
        # The callback answered (often with a redirect or an error page); it has the code.
        pass
    except urllib.error.URLError as error:
        raise LoginError(f"could not reach the MCP client's callback: {error.reason}") from None
