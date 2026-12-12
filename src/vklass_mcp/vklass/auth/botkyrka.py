"""Interactive Botkyrka kommun guardian login using BankID QR.

The flow is human-driven: the caller displays each rotating QR seed and the guardian
approves it in BankID. Sensitive SAML values, cookies and QR seeds are never logged;
this module does not log at all. The flow was derived from the structure of a real
browser login (see ``docs/botkyrka-auth.md``): Vklass starts a SAML request to the
Botkyrka Nexus IdP, the IdP's method chooser forwards to Funktionstjänster eID Connect
for BankID, and the signed response returns through the IdP to Vklass.

Security-sensitive helpers (strict https/443 host checks, byte-exact redirect handling,
QR polling) are shared with the Göteborg adapter so that there is one implementation.
"""

from __future__ import annotations

import json
from html import unescape
from typing import Any
from urllib.parse import parse_qs, urljoin, urlparse, urlunparse

import aiohttp
from bs4 import BeautifulSoup

from .goteborg import (
    BankIDLoginError,
    QRCallback,
    _eid_headers,
    _expect,
    _get_follow_validated,
    _input_value,
    _poll_bankid,
    _require_host,
    _validated_redirect_url,
)

_AUTH_VKLASS_HOST = "auth.vklass.se"
_IDP_HOST = "bkskolfed-idp.botkyrka.se"
_SP_HOST = "bkproxy-sp.botkyrka.se"
_EID_HOST = "eid-connect.funktionstjanster.se"

ALLOWED_HOSTS = frozenset({_AUTH_VKLASS_HOST, _IDP_HOST, _SP_HOST, _EID_HOST})

_AUTH_VKLASS = f"https://{_AUTH_VKLASS_HOST}"
_IDP = f"https://{_IDP_HOST}"
_EID_CONNECT = f"https://{_EID_HOST}"
_BOTKYRKA_ENTITY_ID = "https://botkyrka.se/bkskolfed"


async def authenticate(
    session: aiohttp.ClientSession,
    qr_callback: QRCallback,
    organisation_id: int = 0,
) -> None:
    """Complete the Botkyrka SAML/BankID flow in ``session``.

    Botkyrka's Vklass login carries no ``org`` parameter, so ``organisation_id`` is
    accepted only to share the adapter signature and is ignored. Success means the
    Vklass authentication cookie should be present in the supplied session.
    """

    del organisation_id
    state: dict[str, Any] = {}
    await _bootstrap(session, state)
    await _select_bankid(session, state)
    await _init_bankid(session, state)
    await _poll_bankid(session, state, qr_callback)
    await _handover(session, state)


async def _bootstrap(session: aiohttp.ClientSession, state: dict[str, Any]) -> None:
    _, final_url = await _get_follow_validated(
        session,
        f"{_AUTH_VKLASS}/saml/initiate",
        params={"idp": _BOTKYRKA_ENTITY_ID},
        allowed_hosts={_AUTH_VKLASS_HOST, _IDP_HOST},
    )
    parsed = urlparse(final_url)
    if parsed.hostname != _IDP_HOST or "/wa/chooseAuthmech" not in parsed.path:
        raise BankIDLoginError("Botkyrka bootstrap landed on an unexpected endpoint")

    # The chooser lists its options as "id:label;id:label" in the ``authmechs`` query.
    options = parse_qs(parsed.query).get("authmechs", [None])[0]
    mechanism = _find_bankid_mechanism(options)
    if not mechanism:
        raise BankIDLoginError("Botkyrka BankID login option was not offered")
    state["authmech"] = mechanism


def _find_bankid_mechanism(options: str | None) -> str | None:
    if not options:
        return None
    for option in options.split(";"):
        mechanism, _, label = option.partition(":")
        if mechanism and "bankid" in label.lower():
            return mechanism
    return None


async def _select_bankid(session: aiohttp.ClientSession, state: dict[str, Any]) -> None:
    _, final_url = await _get_follow_validated(
        session,
        f"{_IDP}/wa/auth",
        params={"authmech": state["authmech"]},
        allowed_hosts={_IDP_HOST, _EID_HOST},
    )
    parsed = urlparse(final_url)
    parts = [part for part in parsed.path.split("/") if part]
    aid = parse_qs(parsed.query).get("aid", [None])[0]
    if (
        parsed.hostname != _EID_HOST
        or parts[:3] != ["web", "app", "v1"]
        or len(parts) < 5
        or not aid
    ):
        raise BankIDLoginError("BankID flow landed on an unexpected endpoint")
    state["aid"] = aid
    state["sp_id"] = parts[-1]
    state["app_url"] = urlunparse(parsed._replace(query=""))


async def _init_bankid(session: aiohttp.ClientSession, state: dict[str, Any]) -> None:
    headers = _eid_headers(state, json_content=True)
    async with session.get(
        f"{_EID_CONNECT}/web/res/api/methods",
        headers=headers,
        params={"lang": "sv", "aid": state["aid"], "spId": state["sp_id"]},
        allow_redirects=False,
    ) as response:
        body = await _expect(response, 200, final_host=_EID_HOST)
    try:
        methods = json.loads(body)
    except json.JSONDecodeError as error:
        raise BankIDLoginError("BankID methods response was not JSON") from error

    method_id = _find_qr_method(methods)
    if not method_id:
        raise BankIDLoginError("BankID QR method was not offered by Botkyrka e-ID")
    state["method_id"] = method_id

    async with session.post(
        f"{_EID_CONNECT}/id/bankid/auth",
        headers=headers,
        params={"lang": "sv", "aid": state["aid"], "id": method_id},
        data="",
        allow_redirects=False,
    ) as response:
        order = (await _expect(response, 200, final_host=_EID_HOST)).strip()
    if not order or order.lower().startswith("<html"):
        raise BankIDLoginError("Botkyrka e-ID did not start a BankID order")


def _find_qr_method(methods: Any) -> str | None:
    """Pick the BankID method that shows a QR code for another device."""

    if not isinstance(methods, list):
        return None
    for item in methods:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).lower()
        method_id = item.get("id")
        if method_id and "bankid" in name and "annan enhet" in name:
            return str(method_id)
    return None


async def _handover(session: aiohttp.ClientSession, state: dict[str, Any]) -> None:
    headers = _eid_headers(state)
    async with session.get(
        f"{_EID_CONNECT}/id/finish",
        headers=headers,
        params={"aid": state["aid"]},
        allow_redirects=False,
    ) as response:
        html = await _expect(response, 200, final_host=_EID_HOST)

    form = BeautifulSoup(html, "html.parser").find("form")
    action = urljoin(_EID_CONNECT, unescape(str(form.get("action", "")))) if form else ""
    _require_host(action, _SP_HOST)
    saml_response = _input_value(form, "SAMLResponse")
    if not saml_response:
        raise BankIDLoginError("BankID finish response did not contain a SAML response")
    data = {"SAMLResponse": saml_response}
    relay = _input_value(form, "RelayState")
    if relay:
        data["RelayState"] = relay

    html, final_url = await _post_form_follow_get(
        session,
        action,
        headers={
            **headers,
            "Referer": _EID_CONNECT,
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data=data,
        post_host=_SP_HOST,
        redirect_hosts={_SP_HOST, _IDP_HOST},
    )
    parsed_final = urlparse(final_url)
    if parsed_final.hostname != _IDP_HOST or "/wa/auth/saml" not in parsed_final.path:
        raise BankIDLoginError("Botkyrka SAML handover landed on an unexpected endpoint")

    form = BeautifulSoup(html, "html.parser").find("form")
    action = urljoin(_IDP, unescape(str(form.get("action", "")))) if form else ""
    _require_host(action, _AUTH_VKLASS_HOST)
    if urlparse(action).path != "/saml/assertion":
        raise BankIDLoginError("Botkyrka SAML handover targeted an unexpected path")
    saml_response = _input_value(form, "SAMLResponse")
    if not saml_response:
        raise BankIDLoginError("Botkyrka SAML handover response was incomplete")

    async with session.post(
        action,
        headers={
            "Origin": _IDP,
            "Referer": f"{_IDP}/",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data={"RelayState": _input_value(form, "RelayState") or "", "SAMLResponse": saml_response},
        allow_redirects=False,
    ) as response:
        await _expect(response, 302, final_host=_AUTH_VKLASS_HOST, read_body=False)


async def _post_form_follow_get(
    session: aiohttp.ClientSession,
    url: str,
    *,
    headers: dict[str, str],
    data: dict[str, str],
    post_host: str,
    redirect_hosts: set[str],
    maximum_hops: int = 10,
) -> tuple[str, str]:
    """POST sensitive form data once, then follow only validated GET redirects."""

    _require_host(url, post_host)
    async with session.post(url, headers=headers, data=data, allow_redirects=False) as response:
        body = await response.text()
        status = response.status
        current_url = str(response.url)
        location = response.headers.get("Location")
    for _ in range(maximum_hops + 1):
        if status == 200:
            return body, current_url
        if status in (307, 308):
            raise BankIDLoginError("authentication attempted to replay sensitive POST data")
        if status not in (301, 302, 303) or not location:
            raise BankIDLoginError(f"authentication service returned HTTP {status}")
        next_url = _validated_redirect_url(current_url, location, redirect_hosts)
        async with session.get(next_url, allow_redirects=False) as response:
            body = await response.text()
            status = response.status
            current_url = str(response.url)
            location = response.headers.get("Location")
    raise BankIDLoginError("authentication exceeded the redirect limit")
