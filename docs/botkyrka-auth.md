# Botkyrka kommun: Vklass authentication

Status: implemented in `src/vklass_mcp/vklass/auth/botkyrka.py` and verified
with one live login (see below). The research notes further down were written
before that login, from public guardian guides, one unauthenticated request to
the public entry-point URL, the public Skolfederation member list, two
structure-only reads of user-run browser traces, and the Göteborg module.
No traffic is stored in this repository.

## Live verification (2026-12-12)

The project owner logged in with BankID through a locally run server
(`VKLASS_MUNICIPALITY=botkyrka`, branch `botkyrka-support`) using the terminal
QR login (`vklass-mcp qr`). Observed:

- OAuth plus BankID login succeeded, and a full sync completed in about 3 seconds
  with calendar, care schedule, weekly report, assignment, news, weekly letter,
  meal, absence and notification records.
- Three wards were listed, and news and weekly letters carried Botkyrka school
  tags, so the IdP and organisation wiring is correct.
- No write tools were called.

This confirms the hosts and the flow described below for the QR ("annan enhet")
BankID method. Same-device BankID and Freja eID+ remain untested. Data issues
found during that session (date parsing, study course sync, child filter,
capabilities scope, article text) were fixed separately.

## What public sources establish

Sources (both published 2026-10-23, written for guardians):

- App guide: <https://sites.google.com/botkyrka.se/vklass/startsida/inloggning-via-vklass-app-med-bankid-eller-freja-eid>
- Web guide: <https://sites.google.com/botkyrka.se/vklass/startsida/inloggning-via-dator-eller-webbläsare-med-bankid-eller-freja-eid>

Guardian login methods:

- BankID or Freja eID is recommended. Username and password is the fallback
  for guardians without BankID.
- App flow: choose organisation "Botkyrka kommun" (not the BankID option on
  that first page), then "Botkyrka Skolfederation", then "Logga in med BankID
  och Freja eID", then approve in BankID or Freja eID (QR code or app start).
- Web flow: open `www.botkyrka.se/vklass`, choose "Logga in med BankID och
  Freja eID", then pick one of: BankID on another device, BankID on the same
  device, or Freja eID+. Username and password login is not available on that
  page.

## Findings from the follow-up lookup

The entry-point response was observed twice, once by a fetch agent and once
directly with a single request and redirects disabled. The Skolfederation
member list was read by a fetch agent only and is not independently
re-verified. No redirect was followed past its first response, and no HTML
body was read (the response is a redirect).

- Entry point redirect: a single unauthenticated request to
  `https://www.botkyrka.se/vklass` answered HTTP 302 with Location
  `https://auth.vklass.se/saml/initiate?idp=https%3A%2F%2Fbotkyrka.se%2Fbkskolfed`.
  The target was not requested.
- From that Location (unconfirmed, single source): the Vklass SAML bootstrap
  host is `auth.vklass.se` (the same host Göteborg uses) and the IdP is
  named by the entity ID `https://botkyrka.se/bkskolfed`.
- Skolfederation member list, <https://skolfederation.se/medlemmar/page/4/>:
  "Botkyrka kommun" is listed as a member, linking only to
  `http://www.botkyrka.se/`. The list does not give its role, entity ID or
  endpoints. The metadata aggregate host `fedscope.skolfederation.se` did not
  resolve, and no metadata URL was found on the public pages read.

- Web searches for Botkyrka's Vklass `organisation_id`, a second source for the
  `bkskolfed` entity ID, and the BankID broker (`eid-connect.funktionstjanster.se`)
  found no public document that names or confirms any of them. The
  `organisation_id` and the broker stay unknown; the entity ID stays
  unconfirmed (one source: the redirect header above).
- Web searches for Botkyrka's IdP hostname or SingleSignOnService endpoint
  found no public document naming them. Both stay unknown.

## Findings from browser traces (user-supplied, not verified here)

These come from two HARs of real browser logins that the project owner ran.
The HARs are not in this repository (`*.har` is gitignored). I read only
hostnames, paths, statuses, query parameter names and form field names from
them, never header, cookie or body values. It is one capture, so treat the values as strong leads that need a
second source before they go into an allow-list. Per-session identifiers are
omitted on purpose.

Request sequence in the capture (29 entries, static assets ignored):

1. `www.botkyrka.se/vklass` answers 302.
2. `auth.vklass.se/saml/initiate` (query: `idp` only) answers 302.
3. `bkskolfed-idp.botkyrka.se/wa/auth/saml/` (query: `SAMLRequest`, `SigAlg`,
   `Signature`, so HTTP-Redirect binding) answers 302.
4. `bkskolfed-idp.botkyrka.se/wa/chooseAuthmech` (query: `authmechs`) answers
   200 and is the login-method chooser page.
5. `bkskolfed-idp.botkyrka.se/wa/auth` (query: `authmech`) answers 302.
6. `eid-connect.funktionstjanster.se/saml2/<id>/sso/get` (HTTP-Redirect SAML
   request) answers 302.
7. `eid-connect.funktionstjanster.se/web/app/v1/<id>/<id>/` (query: `aid`,
   `lang`) and its helper calls under `/web/res/api/` (`supportedLangs`,
   `text`, `inactive`, `status`, `methods`) answer 200.

A second, complete HAR (141 entries, a QR login through to the Vklass custodian
page) continues the same sequence. Only structure was read from it: hosts,
paths, statuses, form field names and the status field's values. No cookies,
SAML payloads, QR seeds or page contents were read, and none are stored here.

8. `eid-connect.funktionstjanster.se/id/bankid/auth` (POST, query `aid`, `id`,
   `lang`) answers 200 and starts the order.
9. Repeated `/id/bankid/qr` and `/id/bankid/status` (query `aid`), with status
   values `pending` and then `complete`, plus one `getExtensionInfo` call.
10. `/id/finish` (query `aid`) answers 200 with an HTML form containing a
    `SAMLResponse` field.
11. That form is POSTed to `bkproxy-sp.botkyrka.se/wa/auth/saml/` (field:
    `SAMLResponse`) and answers 302 back to
    `bkskolfed-idp.botkyrka.se/wa/auth/saml/`.
12. `bkskolfed-idp.botkyrka.se/wa/auth/saml/` (GET) answers 200 with an HTML
    form (fields `RelayState`, `SAMLResponse`) whose action is
    `auth.vklass.se/saml/assertion`.
13. POST to `auth.vklass.se/saml/assertion` (field `SAMLResponse`) answers 302
    to `/process`, which answers 302 to `custodian.vklass.se`, which serves the
    logged-in pages.

Observed facts for a module:

- The BankID endpoints `/id/bankid/auth`, `/qr`, `/status` and `/id/finish`
  and the `pending`/`complete` status values match what `goteborg.py` uses,
  so `_poll_bankid` logic should carry over. Only the web-app path (`v1`) and
  the surrounding SAML hops differ.
- The chooser lists three IdP login options: "BankID och Freja eID", "Logga in
  som Elev" and "Logga in som Personal". Choosing the first goes to
  `/wa/auth?authmech=<opaque id>`; that opaque id is from one capture and
  should be matched by label ("BankID och Freja eID"), not hard-coded.
- The `methods` call offers: BankID annan enhet, BankID samma enhet, Freja
  eID+ samma enhet, Freja eID+ annan enhet, and eIDAS. The QR flow in the
  capture used the "annan enhet" BankID method, which `goteborg.py` selects by
  matching "bankid" in the method.
- Hosts seen on the whole path: `www.botkyrka.se`, `auth.vklass.se`,
  `bkskolfed-idp.botkyrka.se`, `bkproxy-sp.botkyrka.se`,
  `eid-connect.funktionstjanster.se`, and `custodian.vklass.se` as the final
  destination. All were served over HTTPS in the capture.

- Flow: `botkyrka.se/vklass`, then Vklass, then a SAML AuthnRequest from Vklass
  to the IdP with entity ID `https://botkyrka.se/bkskolfed` (matches the
  redirect header above).
- IdP SSO endpoint (HTTP-Redirect binding):
  `https://bkskolfed-idp.botkyrka.se/wa/auth/saml/`. The IdP is a Nexus Hybrid
  Access gateway offering three login options: BankID/Freja eID, Elev, and
  Personal.
- BankID path: the gateway acts as a SAML SP (`https://botkyrka.se/bkproxy`)
  and hands off to Funktionstjänster eID Connect, so the broker is probably
  `eid-connect.funktionstjanster.se` as in Göteborg. The exact eID Connect
  paths are omitted; confirm the host before relying on it.
- The trace shows no `organisation_id`. Note that the entry-point redirect
  above carries only an `idp` parameter and no `org` parameter, unlike the
  Göteborg bootstrap in `goteborg.py`, which sends `org`.
- The SSO endpoint comes from a live login flow, not from Skolfederation
  metadata, so it is not proven that the metadata says the same.

Differences from the Göteborg module that a Botkyrka module must handle:

- The e-ID Connect web app path is `/web/app/v1/...`, while `goteborg.py`
  requires `/web/app/v2/` after the POST (`_start_qr_flow`) and raises
  otherwise. Botkyrka's path would fail that check.
- Botkyrka's SAML requests use HTTP-Redirect binding with a signature in the
  query string (Göteborg's SAML hand-offs are POST forms). That is a
  different request shape, so the redirect-following helpers need review.
- The IdP shows a method chooser (`/wa/chooseAuthmech`, `/wa/auth?authmech=`)
  instead of Göteborg's `ITFIM_WAYF_IDP` button list. The BankID `authmech`
  value is an opaque id, so the module picks it by label (format below).

Response formats observed in the capture (structure only, ids replaced):

- Chooser options: the `authmechs` query value on `/wa/chooseAuthmech` is a
  `;`-separated list of `id:label` pairs, for example
  `<id>:BankID och Freja eID;Logga in som Elev:Logga in som Elev;<id>:Logga in som Personal`.
  The chosen pair's id is sent as `/wa/auth?authmech=<id>`.
- eID Connect methods: `/web/res/api/methods` returns a JSON list of objects
  with an `id` key and a `name` key, for example
  `{"id": "<id>", "name": "BankID annan enhet (loa3-default)"}`. The chosen
  object's `id` is sent as the `id` query parameter of `/id/bankid/auth`.
- The bootstrap URL has no `org` parameter.

## What is not established (unknown, do not guess)

- Independent confirmation of the hosts. The IdP and SP hosts
  (`bkskolfed-idp.botkyrka.se`, `bkproxy-sp.botkyrka.se`) and the SSO path
  come from the captures only; no public page or Skolfederation metadata
  gives them. The captures are from the same login, so they are one source.
  An allow-list built from them is reasonable only if you accept that risk, or
  after Skolfederation, Vklass or Botkyrka confirms them.
- Whether the web flow also goes through Skolfederation. Only the app guide
  names it. The captured browser flow goes through the same IdP either way.
- Botkyrka's Vklass `organisation_id`, and whether Botkyrka needs one at all.
  Göteborg uses 189/190; the captures have none, and the entry redirect has no
  `org` parameter, so the module may not need one. Ask Botkyrka or Vklass.
- Whether the same-device BankID and Freja eID+ methods behave like the QR
  ("annan enhet") method. Only the QR path was captured.
- Whether `/web/app/v1/` is stable or varies per login. One capture shows it.

Next steps, still without live login: ask Skolfederation, Vklass or Botkyrka
to confirm the IdP host and the `organisation_id`; look for Skolfederation
metadata for the `bkskolfed` entity ID (the public pages read do not name a
metadata location, and `fedscope.skolfederation.se` did not resolve).

## Göteborg module to mirror

`src/vklass_mcp/vklass/auth/goteborg.py`:

- Constants for each party (lines 26-29): `auth.vklass.se`,
  `authpub.goteborg.se`, `eid-connect.funktionstjanster.se`, and the IdP URL.
- `authenticate(session, qr_callback, organisation_id)` runs `_bootstrap`,
  `_start_qr_flow`, `_init_bankid`, `_poll_bankid`, `_handover`.
- Strict host allow-listing: `_is_https_host` (https, exact host, port 443),
  `_require_host`, `_validated_redirect_url`, `_expect(final_host=...)`.
  Redirects are followed manually, and sensitive POSTs are never replayed
  (307/308 are rejected).
- Secrets (SAML values, cookies, QR seeds) are never logged.
- Wiring: `vklass/auth/__init__.py` re-exports `authenticate`, `client.py`
  calls it directly in `authenticate_bankid`, and `config.py` sets
  `organisation_id = 190`. There is no registry in the code today, so the
  "registry entry" in CLAUDE.md means adding a selection point, for example
  keyed by `organisation_id`.

## Implications for a Botkyrka module

1. Same shape: Vklass `saml/initiate` bootstrap, IdP, BankID broker, SAML
   handover to `auth.vklass.se/saml/assertion`. This is an assumption based on
   Göteborg, and it is unconfirmed for Botkyrka.
2. The host allow-list must be filled from verified hosts only. Until the IdP
   hosts are confirmed, the module cannot be written safely.
3. Needs: its own module, a config setting for Botkyrka's `organisation_id`
   and a way to choose the module per organisation.
4. Tests must use sanitised fixtures with no real network access.
