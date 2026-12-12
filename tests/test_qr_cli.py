"""Terminal QR login tests using a fake opener; no network access."""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from email.message import Message
from typing import Any

import pytest

from vklass_mcp.auth_ui import render_qr_text
from vklass_mcp.qr_cli import LoginError, run

BASE = "http://127.0.0.1:8000"
AUTHORIZE = f"{BASE}/authorize?response_type=code&client_id=fake"
FLOW = f"{BASE}/auth/vklass/fake-flow"
CALLBACK = "http://localhost:53999/callback?code=fake-code&state=fake-state"


class _Response:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self._body = body
        self.status = status
        self.headers = Message()

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def _redirect(url: str, location: str) -> urllib.error.HTTPError:
    headers = Message()
    headers["Location"] = location
    return urllib.error.HTTPError(url, 302, "Found", headers, io.BytesIO(b""))


class FakeOpener:
    def __init__(self, statuses: list[dict[str, Any]], approve: dict[str, Any] | None = None):
        self.statuses = statuses
        self.approve = approve or {"status": "complete", "redirect_url": CALLBACK}
        self.calls: list[tuple[str, str, dict[str, str]]] = []

    def open(self, request: Any) -> _Response:
        if isinstance(request, str):
            url, method, headers = request, "GET", {}
        else:
            url, method = request.full_url, request.get_method()
            headers = {k.lower(): v for k, v in request.header_items()}
        self.calls.append((method, url, headers))
        if url == AUTHORIZE:
            raise _redirect(url, "/auth/vklass/fake-flow")
        if url == f"{FLOW}/start":
            return _Response(b'{"status": "queued"}')
        if url == f"{FLOW}/status":
            return _Response(json.dumps(self.statuses.pop(0)).encode())
        if url == f"{FLOW}/qr.txt":
            return _Response(b"[QR]\n")
        if url in (f"{FLOW}/approve", f"{FLOW}/deny"):
            return _Response(json.dumps(self.approve).encode())
        if url == CALLBACK:
            return _Response(b"ok")
        raise AssertionError(f"unexpected request {method} {url}")


def _statuses() -> list[dict[str, Any]]:
    return [
        {"status": "authenticating", "qr_available": True, "qr_revision": 1},
        {"status": "authenticating", "qr_available": True, "qr_revision": 1},
        {"status": "authenticating", "qr_available": True, "qr_revision": 2},
        {"status": "consent", "message": "Authenticated as Fake Guardian.", "qr_available": False},
    ]


def test_full_terminal_login_delivers_callback() -> None:
    opener = FakeOpener(_statuses())
    out = io.StringIO()

    code = run(AUTHORIZE, out=out, ask=lambda _: "y", opener=opener, sleep=lambda _: None)

    assert code == 0
    urls = [url for _, url, _ in opener.calls]
    assert urls.count(f"{FLOW}/qr.txt") == 2  # redrawn only when the revision changes
    assert urls[-2:] == [f"{FLOW}/approve", CALLBACK]
    assert "Authorized" in out.getvalue()
    assert "fake-code" not in out.getvalue()  # the OAuth code is delivered, not printed


def test_posts_carry_the_ui_header_and_server_origin() -> None:
    opener = FakeOpener(_statuses())

    run(AUTHORIZE, out=io.StringIO(), ask=lambda _: "y", opener=opener, sleep=lambda _: None)

    posts = [(url, headers) for method, url, headers in opener.calls if method == "POST"]
    assert [url for url, _ in posts] == [f"{FLOW}/start", f"{FLOW}/approve"]
    for _, headers in posts:
        assert headers["x-vklass-oauth"] == "1"
        assert headers["origin"] == BASE


def test_declining_consent_denies() -> None:
    opener = FakeOpener(_statuses())

    code = run(AUTHORIZE, out=io.StringIO(), ask=lambda _: "n", opener=opener, sleep=lambda _: None)

    assert code == 1
    assert (f"{FLOW}/deny") in [url for _, url, _ in opener.calls]


def test_non_loopback_callback_is_printed_not_requested() -> None:
    remote = "https://client.example.test/callback?code=fake-code"
    opener = FakeOpener(_statuses(), approve={"status": "complete", "redirect_url": remote})
    out = io.StringIO()

    run(AUTHORIZE, out=out, ask=lambda _: "y", opener=opener, sleep=lambda _: None)

    assert remote in out.getvalue()
    assert remote not in [url for _, url, _ in opener.calls]


def test_server_error_state_stops_the_login() -> None:
    opener = FakeOpener([{"status": "error", "message": "Vklass authentication failed"}])

    with pytest.raises(LoginError, match="Vklass authentication failed"):
        run(AUTHORIZE, out=io.StringIO(), ask=lambda _: "y", opener=opener, sleep=lambda _: None)


def test_rejects_urls_that_are_not_authorize_endpoints() -> None:
    for url in ("ftp://127.0.0.1/authorize", f"{BASE}/somewhere", "not a url"):
        with pytest.raises(LoginError):
            run(url, out=io.StringIO(), ask=lambda _: "y", opener=FakeOpener([]))


def test_rejects_flow_redirect_to_another_origin() -> None:
    class Evil(FakeOpener):
        def open(self, request: Any) -> _Response:
            url = request if isinstance(request, str) else request.full_url
            if url == AUTHORIZE:
                raise _redirect(url, "https://evil.invalid/auth/vklass/x")
            return super().open(request)

    with pytest.raises(LoginError, match="unexpected"):
        run(AUTHORIZE, out=io.StringIO(), ask=lambda _: "y", opener=Evil([]))


def test_render_qr_text_draws_a_block_code() -> None:
    art = render_qr_text("bankid.fake-seed")
    lines = art.strip("\n").splitlines()
    assert len(lines) > 10
    assert any(ch in art for ch in "█▀▄")


def test_clean_url_rejoins_terminal_wrapped_urls() -> None:
    from vklass_mcp.qr_cli import clean_url

    wrapped = ["http://127.0.0.1:8000/authorize?client_id=fake-cli ent-id&state=ab\ncd"]
    assert (
        clean_url(wrapped) == "http://127.0.0.1:8000/authorize?client_id=fake-client-id&state=abcd"
    )
    assert clean_url(["http://h/authorize?a=1", "&b=2"]) == "http://h/authorize?a=1&b=2"
