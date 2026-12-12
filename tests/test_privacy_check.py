"""Tests for scripts/privacy_check.py. Identity numbers are generated, never written literally."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "privacy_check", Path(__file__).parent.parent / "scripts" / "privacy_check.py"
)
assert _SPEC and _SPEC.loader
privacy_check = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(privacy_check)


def _with_check_digit(nine: str) -> str:
    for digit in "0123456789":
        if privacy_check.luhn_ok(nine + digit):
            return nine + digit
    raise AssertionError("no check digit")


def _scan(text: str, denylist: list[str] | None = None, path: str = "src/x.py") -> list[str]:
    return privacy_check.scan([("", path, 1, text)], denylist or [])


def test_detects_valid_personal_identity_numbers_in_common_forms() -> None:
    number = _with_check_digit("121212121")  # YYMMDD + 3 digits, plus generated check digit
    for text in (number, f"{number[:6]}-{number[6:]}", f"19{number[:6]}-{number[6:]}"):
        assert _scan(f"value = '{text}'"), text


def test_ignores_numbers_that_fail_luhn_or_date_rules() -> None:
    valid = _with_check_digit("121212121")
    wrong_check = valid[:-1] + str((int(valid[-1]) + 1) % 10)
    assert not _scan(wrong_check)
    assert not _scan(_with_check_digit("121312121"))  # month 13
    assert not _scan("deadbeef1212121212cafe")  # inside a hex token
    assert not _scan("2026-12-11T00:00:00")


def test_emails_allow_example_and_noreply_but_flag_real_domains() -> None:
    assert not _scan("Co-Authored-By: Claude <noreply@anthropic.com>")
    assert not _scan("guardian@example.com and x@client.test and y@host.invalid")
    assert not _scan("@pytest.mark.asyncio")
    findings = _scan("contact: someone@gmail.com")  # privacy-check: allow (invented address)
    assert findings and "gmail.com" in findings[0]


def test_denylist_matches_case_insensitively_without_echoing_value() -> None:
    findings = _scan("child = 'Secret Child Name'", ["secret child name"])
    assert findings == ["src/x.py:1: private denylist entry #1"]
    assert "Secret" not in findings[0]


def test_allow_marker_and_lock_files_are_skipped() -> None:
    number = _with_check_digit("121212121")
    assert not _scan(f"{number}  # privacy-check: allow")
    assert not _scan(number, path="uv.lock")


def test_patch_parsing_reports_new_line_numbers_and_commit() -> None:
    patch = "\n".join(
        [
            "commit 0123456789abcdef",
            "+++ b/docs/note.md",
            "@@ -1,0 +5,2 @@",
            "+first",
            "+second",
        ]
    )
    lines = list(privacy_check.added_lines_from_patch(patch))
    assert lines == [
        ("01234567:", "docs/note.md", 5, "first"),
        ("01234567:", "docs/note.md", 6, "second"),
    ]


def test_denylist_is_read_from_env_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    listing = tmp_path / "private.txt"
    listing.write_text("# comment\nab\nAlva Example\n", encoding="utf-8")
    monkeypatch.setenv("VKLASS_PRIVATE_STRINGS", str(listing))
    assert privacy_check.load_denylist() == ["alva example"]  # short entries ignored


def test_ssh_targets_on_ip_addresses_are_not_emails() -> None:
    assert not _scan('HOST="deploy@192.0.2.10"')
