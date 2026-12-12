import pytest
from pydantic import ValidationError

from vklass_mcp.config import Settings
from vklass_mcp.vklass.auth import AUTHENTICATORS, get_authenticator, goteborg


def test_default_municipality_is_goteborg() -> None:
    assert Settings(_env_file=None).municipality == "goteborg"


def test_registry_returns_the_goteborg_adapter() -> None:
    assert get_authenticator("goteborg") is goteborg.authenticate
    assert "goteborg" in AUTHENTICATORS


def test_unknown_municipality_is_rejected_by_registry() -> None:
    with pytest.raises(ValueError, match="unsupported municipality"):
        get_authenticator("nowhere")


def test_unknown_municipality_is_rejected_by_settings() -> None:
    with pytest.raises(ValidationError):
        Settings(municipality="nowhere", _env_file=None)  # type: ignore[arg-type]


def test_settings_municipalities_are_all_registered() -> None:
    allowed = Settings.model_fields["municipality"].annotation.__args__  # type: ignore[union-attr]
    assert set(allowed) <= set(AUTHENTICATORS)
