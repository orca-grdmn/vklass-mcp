"""Botkyrka BankID adapter tests using a fake session and sanitised fixtures only.

Every host, identifier and value below is invented. No real network access is made.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

import pytest

from vklass_mcp.config import Settings
from vklass_mcp.vklass.auth import AUTHENTICATORS, botkyrka
from vklass_mcp.vklass.auth.goteborg import BankIDLoginError

IDP = "https://bkskolfed-idp.botkyrka.se"
SP = "https://bkproxy-sp.botkyrka.se"
EID = "https://eid-connect.funktionstjanster.se"
VKLASS = "https://auth.vklass.se"

# Signed SAML-style query kept deliberately awkward: it must reach the server unchanged.
SIGNED_QUERY = "SAMLRequest=fake%2Frequest%2Bvalue%3D&SigAlg=fake-alg&Signature=fake%2Bsig%3D%3D"
CHOOSER_OPTIONS = (
    "mech-bankid%3ABankID+och+Freja+eID%3B"
    "Logga+in+som+Elev%3ALogga+in+som+Elev%3B"
    "mech-staff%3ALogga+in+som+Personal"
)
APP_PATH = "/web/app/v1/fake-app/fake-sp/"
FAKE_SAML = "FAKE-SAML-RESPONSE-VALUE"
FAKE_QR = "bankid.fake-qr-seed"
FAKE_ORDER = "FAKE-ORDER-REF"

Handler = Callable[[str, Any], "FakeResponse"]


class FakeResponse:
    def __init__(
        self,
        url: str,
        status: int = 200,
        body: str = "",
        location: str | None = None,
    ) -> None:
        self.url = url
        self.status = status
        self._body = body
        self.headers = {"Location": location} if location else {}

    async def text(self) -> str:
        return self._body

    async def read(self) -> bytes:
        return self._body.encode()


class _Context:
    def __init__(self, response: FakeResponse) -> None:
        self._response = response

    async def __aenter__(self) -> FakeResponse:
        return self._response

    async def __aexit__(self, *exc: object) -> None:
        return None


class FakeSession:
    """Routes requests to handlers keyed by (method, host + path) and records them."""

    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], Handler] = {}
        self.requests: list[tuple[str, str, Any]] = []

    def route(self, method: str, url: str, handler: Handler) -> None:
        parsed = urlparse(url)
        self.routes[(method, f"{parsed.hostname}{parsed.path}")] = handler

    def get(self, url: Any, **kwargs: Any) -> _Context:
        return self._dispatch("GET", url, kwargs)

    def post(self, url: Any, **kwargs: Any) -> _Context:
        return self._dispatch("POST", url, kwargs)

    def _dispatch(self, method: str, url: Any, kwargs: dict[str, Any]) -> _Context:
        text = str(url)
        params = kwargs.get("params")
        if params:
            separator = "&" if "?" in text else "?"
            text += separator + "&".join(f"{key}={value}" for key, value in params.items())
        self.requests.append((method, text, kwargs.get("data")))
        parsed = urlparse(text)
        handler = self.routes.get((method, f"{parsed.hostname}{parsed.path}"))
        if handler is None:
            raise AssertionError(f"unexpected request {method} {parsed.hostname}{parsed.path}")
        return _Context(handler(text, kwargs.get("data")))


def _redirect(to: str, status: int = 302) -> Handler:
    return lambda url, _data: FakeResponse(url, status=status, location=to)


def _build_flow(session: FakeSession) -> list[str]:
    """Wire a complete happy-path Botkyrka login. Returns the list of QR seeds shown."""

    status_calls = {"count": 0}
    chooser_url = f"{IDP}/wa/chooseAuthmech?authmechs={CHOOSER_OPTIONS}"

    session.route(
        "GET", f"{VKLASS}/saml/initiate", _redirect(f"{IDP}/wa/auth/saml/?{SIGNED_QUERY}")
    )
    session.route("GET", f"{IDP}/wa/auth/saml/", _redirect(chooser_url))
    session.route("GET", f"{IDP}/wa/chooseAuthmech", lambda url, _d: FakeResponse(url, body="ok"))
    session.route(
        "GET",
        f"{IDP}/wa/auth",
        _redirect(f"{EID}/saml2/fake-id/sso/get?{SIGNED_QUERY}"),
    )
    session.route(
        "GET",
        f"{EID}/saml2/fake-id/sso/get",
        _redirect(f"{EID}{APP_PATH}?aid=fake-aid&lang=sv"),
    )
    session.route("GET", f"{EID}{APP_PATH}", lambda url, _d: FakeResponse(url, body="app"))
    methods = [
        {"id": "m-other", "name": "BankID annan enhet (loa3-default)"},
        {"id": "m-same", "name": "BankID samma enhet (loa3-default)"},
        {"id": "m-freja", "name": "Freja eID+ annan enhet (loa3-default)"},
    ]
    session.route(
        "GET",
        f"{EID}/web/res/api/methods",
        lambda url, _d: FakeResponse(url, body=json.dumps(methods)),
    )
    session.route(
        "POST", f"{EID}/id/bankid/auth", lambda url, _d: FakeResponse(url, body=FAKE_ORDER)
    )

    def status(url: str, _data: Any) -> FakeResponse:
        status_calls["count"] += 1
        value = "pending" if status_calls["count"] < 2 else "complete"
        return FakeResponse(url, body=json.dumps({"status": value}))

    session.route("GET", f"{EID}/id/bankid/status", status)
    session.route("GET", f"{EID}/id/bankid/qr", lambda url, _d: FakeResponse(url, body=FAKE_QR))
    session.route(
        "GET",
        f"{EID}/id/finish",
        lambda url, _d: FakeResponse(
            url,
            body=(
                f'<form action="{SP}/wa/auth/saml/"><input name="SAMLResponse" '
                f'value="{FAKE_SAML}"></form>'
            ),
        ),
    )
    session.route("POST", f"{SP}/wa/auth/saml/", _redirect(f"{IDP}/wa/auth/saml/?done=1"))
    session.routes[("GET", "bkskolfed-idp.botkyrka.se/wa/auth/saml/")] = _idp_saml_handler(
        chooser_url
    )
    session.route(
        "POST",
        f"{VKLASS}/saml/assertion",
        lambda url, _d: FakeResponse(url, 302, location="/process"),
    )
    return []


def _idp_saml_handler(chooser_url: str) -> Handler:
    """The IdP SAML endpoint answers the signed request with a redirect, then the form."""

    def handler(url: str, _data: Any) -> FakeResponse:
        if "done=1" in url:
            body = (
                f'<form action="{VKLASS}/saml/assertion">'
                '<input name="RelayState" value="">'
                f'<input name="SAMLResponse" value="{FAKE_SAML}"></form>'
            )
            return FakeResponse(url, body=body)
        return FakeResponse(url, status=302, location=chooser_url)

    return handler


async def _run(session: FakeSession) -> list[str]:
    seeds: list[str] = []

    async def show(seed: str) -> None:
        seeds.append(seed)

    await botkyrka.authenticate(session, show)  # type: ignore[arg-type]
    return seeds


@pytest.fixture(autouse=True)
def _fast_polling(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr("vklass_mcp.vklass.auth.goteborg.asyncio.sleep", no_sleep)


async def test_full_flow_succeeds_with_fake_session() -> None:
    session = FakeSession()
    _build_flow(session)

    seeds = await _run(session)

    assert seeds == [FAKE_QR]
    methods_used = [url for method, url, _ in session.requests if "bankid/auth" in url]
    assert methods_used and "id=m-other" in methods_used[0]
    posts = [(url, data) for method, url, data in session.requests if method == "POST"]
    assert [urlparse(url).hostname for url, _ in posts] == [
        "eid-connect.funktionstjanster.se",
        "bkproxy-sp.botkyrka.se",
        "auth.vklass.se",
    ]


async def test_signed_saml_query_is_forwarded_byte_exact() -> None:
    session = FakeSession()
    _build_flow(session)

    await _run(session)

    requested = [url for _, url, _ in session.requests]
    assert f"{IDP}/wa/auth/saml/?{SIGNED_QUERY}" in requested
    assert f"{EID}/saml2/fake-id/sso/get?{SIGNED_QUERY}" in requested


async def test_chooser_option_is_picked_by_label_not_position() -> None:
    session = FakeSession()
    _build_flow(session)

    await _run(session)

    chosen = [url for _, url, _ in session.requests if urlparse(url).path == "/wa/auth"]
    assert chosen == [f"{IDP}/wa/auth?authmech=mech-bankid"]


def test_chooser_without_bankid_option_is_not_matched() -> None:
    assert botkyrka._find_bankid_mechanism("a:Logga in som Elev;b:Logga in som Personal") is None
    assert botkyrka._find_bankid_mechanism(None) is None
    assert botkyrka._find_bankid_mechanism("x:BankID och Freja eID") == "x"


def test_qr_method_requires_bankid_on_another_device() -> None:
    methods = [
        {"id": "1", "name": "BankID samma enhet"},
        {"id": "2", "name": "Freja eID+ annan enhet"},
    ]
    assert botkyrka._find_qr_method(methods) is None
    methods.append({"id": "3", "name": "BankID annan enhet (loa3)"})
    assert botkyrka._find_qr_method(methods) == "3"
    assert botkyrka._find_qr_method({"not": "a list"}) is None


async def test_rejects_unexpected_redirect_host() -> None:
    session = FakeSession()
    _build_flow(session)
    session.route(
        "GET",
        f"{VKLASS}/saml/initiate",
        _redirect("https://bkskolfed-idp.botkyrka.se.evil.invalid/wa/auth/saml/?x=1"),
    )

    with pytest.raises(BankIDLoginError, match="unexpected host"):
        await _run(session)


async def test_rejects_plain_http_and_foreign_port() -> None:
    for target in (
        "http://bkskolfed-idp.botkyrka.se/wa/auth/saml/",
        "https://bkskolfed-idp.botkyrka.se:8443/wa/auth/saml/",
    ):
        session = FakeSession()
        _build_flow(session)
        session.route("GET", f"{VKLASS}/saml/initiate", _redirect(target))
        with pytest.raises(BankIDLoginError):
            await _run(session)


async def test_rejects_app_path_that_is_not_v1() -> None:
    session = FakeSession()
    _build_flow(session)
    session.route(
        "GET",
        f"{EID}/saml2/fake-id/sso/get",
        _redirect(f"{EID}/web/app/v2/fake-app/fake-sp/?aid=fake-aid&lang=sv"),
    )
    session.route(
        "GET", f"{EID}/web/app/v2/fake-app/fake-sp/", lambda url, _d: FakeResponse(url, body="x")
    )

    with pytest.raises(BankIDLoginError, match="unexpected endpoint"):
        await _run(session)


async def test_rejects_finish_form_targeting_another_host() -> None:
    session = FakeSession()
    _build_flow(session)
    session.route(
        "GET",
        f"{EID}/id/finish",
        lambda url, _d: FakeResponse(
            url,
            body=(
                '<form action="https://evil.invalid/wa/auth/saml/">'
                f'<input name="SAMLResponse" value="{FAKE_SAML}"></form>'
            ),
        ),
    )

    with pytest.raises(BankIDLoginError, match="unexpected host"):
        await _run(session)
    assert not any("evil.invalid" in url for _, url, _ in session.requests)


async def test_never_replays_sensitive_post_on_307() -> None:
    session = FakeSession()
    _build_flow(session)
    session.route("POST", f"{SP}/wa/auth/saml/", _redirect(f"{IDP}/wa/auth/saml/", status=307))

    with pytest.raises(BankIDLoginError, match="replay"):
        await _run(session)
    assert [m for m, url, _ in session.requests if m == "POST" and "bkproxy" in url] == ["POST"]


async def test_assertion_must_target_vklass_saml_assertion() -> None:
    session = FakeSession()
    _build_flow(session)
    session.routes[("GET", "bkskolfed-idp.botkyrka.se/wa/auth/saml/")] = lambda url, _d: (
        FakeResponse(
            url,
            body=(
                f'<form action="{VKLASS}/elsewhere">'
                f'<input name="SAMLResponse" value="{FAKE_SAML}"></form>'
            ),
        )
        if "done=1" in url
        else FakeResponse(url, 302, location=f"{IDP}/wa/chooseAuthmech?authmechs={CHOOSER_OPTIONS}")
    )

    with pytest.raises(BankIDLoginError, match="unexpected path"):
        await _run(session)


async def test_secrets_are_never_logged(caplog: pytest.LogCaptureFixture) -> None:
    session = FakeSession()
    _build_flow(session)

    with caplog.at_level(logging.DEBUG):
        await _run(session)

    logged = "\n".join(record.getMessage() for record in caplog.records)
    for secret in (FAKE_SAML, FAKE_QR, FAKE_ORDER, "fake-aid", "fake%2Fsig"):
        assert secret not in logged


def test_allowed_hosts_are_exactly_the_documented_four() -> None:
    assert {
        "auth.vklass.se",
        "bkskolfed-idp.botkyrka.se",
        "bkproxy-sp.botkyrka.se",
        "eid-connect.funktionstjanster.se",
    } == botkyrka.ALLOWED_HOSTS


def test_botkyrka_is_registered_and_selectable() -> None:
    assert AUTHENTICATORS["botkyrka"] is botkyrka.authenticate
    assert Settings(municipality="botkyrka", _env_file=None).municipality == "botkyrka"
