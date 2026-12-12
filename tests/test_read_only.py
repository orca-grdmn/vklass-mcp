"""VKLASS_READ_ONLY: no absence tools, no vklass.write advertised or granted."""

import base64
import hashlib
from pathlib import Path
from urllib.parse import urlparse

import httpx
import pytest
from mcp.shared.auth import OAuthClientInformationFull

from vklass_mcp.app import Application
from vklass_mcp.config import Settings
from vklass_mcp.mcp_server import capabilities_payload

WRITE_TOOLS = {"vklass_report_absence_today", "vklass_report_absence_period"}


def _settings(tmp_path: Path, read_only: bool) -> Settings:
    return Settings(
        data_dir=tmp_path,
        public_base_url="http://127.0.0.1:8000",
        state_key="state-encryption-key-for-tests",
        read_only=read_only,
        _env_file=None,
    )


async def _tool_names(app: Application) -> set[str]:
    return {tool.name for tool in await app.mcp.list_tools()}


async def test_default_server_registers_absence_tools(tmp_path: Path) -> None:
    app = Application(_settings(tmp_path, read_only=False))
    assert await _tool_names(app) >= WRITE_TOOLS


async def test_read_only_server_has_no_absence_tools(tmp_path: Path) -> None:
    app = Application(_settings(tmp_path, read_only=True))
    names = await _tool_names(app)
    assert not WRITE_TOOLS & names
    assert "vklass_list_news" in names


def test_capabilities_report_server_read_only() -> None:
    payload = capabilities_payload(["vklass.read", "vklass.write"], server_read_only=True)
    assert payload["read_only"] is True
    assert payload["server_read_only"] is True


@pytest.mark.asyncio
async def test_read_only_server_neither_advertises_nor_grants_write(tmp_path: Path) -> None:
    app = Application(_settings(tmp_path, read_only=True))
    await app.provider.open()
    try:
        # A client registered for write before read-only mode was switched on.
        await app.provider.register_client(
            OAuthClientInformationFull(
                client_id="legacy-writer",
                redirect_uris=["http://127.0.0.1:8765/callback"],
                token_endpoint_auth_method="none",
                grant_types=["authorization_code", "refresh_token"],
                response_types=["code"],
                scope="vklass.read vklass.write",
            )
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as http:
            metadata = await http.get("/.well-known/oauth-authorization-server")
            assert metadata.json()["scopes_supported"] == ["vklass.read"]

            new_writer = await http.post(
                "/register",
                json={
                    "redirect_uris": ["http://127.0.0.1:8766/callback"],
                    "token_endpoint_auth_method": "none",
                    "grant_types": ["authorization_code", "refresh_token"],
                    "response_types": ["code"],
                    "scope": "vklass.read vklass.write",
                },
            )
            assert new_writer.status_code == 400

            challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(b"v" * 64).digest()).decode().rstrip("=")
            )
            authorization = await http.get(
                "/authorize",
                params={
                    "client_id": "legacy-writer",
                    "redirect_uri": "http://127.0.0.1:8765/callback",
                    "response_type": "code",
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "scope": "vklass.read vklass.write",
                    "resource": app.settings.resource_server_url,
                },
            )
            assert authorization.status_code == 302
            flow_id = urlparse(authorization.headers["location"]).path.rsplit("/", 1)[-1]
            flow = app.provider.get_flow(flow_id)
            assert flow is not None
            assert flow.params.scopes == ["vklass.read"]
    finally:
        await app.provider.close()
