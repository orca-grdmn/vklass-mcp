"""Regression tests for date parsing, capabilities and child filtering (fake data only)."""

from vklass_mcp.mcp_server import capabilities_payload, record_matches_child
from vklass_mcp.parsers import _iso_date, normalize_news_item


def test_iso_dates_are_not_read_day_first() -> None:
    # 11 December, Stockholm midnight is 23:00 UTC on 10 December.
    assert _iso_date("2026-12-11T00:00:00") == "2026-12-10T23:00:00+00:00"
    assert _iso_date("2026-12-11") == "2026-12-10T23:00:00+00:00"
    assert _iso_date("2026-03-05T08:30:00+01:00") == "2026-03-05T07:30:00+00:00"


def test_non_iso_swedish_dates_stay_day_first() -> None:
    assert _iso_date("11/12/2026") == "2026-12-10T23:00:00+00:00"


def test_dotnet_min_date_means_no_date() -> None:
    assert _iso_date("0001-01-01T00:00:00") is None
    assert _iso_date("0001-01-01") is None


def test_news_publish_date_keeps_its_day() -> None:
    record = normalize_news_item({"id": 1, "title": "Veckobrev v50", "publishDate": "2026-12-11"})
    assert record["source_updated_at"].startswith("2026-12-10T23:00")


def test_capabilities_follow_token_scopes() -> None:
    assert capabilities_payload(["vklass.read"])["read_only"] is True
    assert capabilities_payload([])["read_only"] is True
    assert capabilities_payload(["vklass.read", "vklass.write"])["read_only"] is False


def test_news_child_filter_matches_by_name() -> None:
    targeted = {"data": {"children": [{"id": 0, "value": "0", "name": "Alva Example"}]}}
    general = {"data": {"title": "Till alla vårdnadshavare"}}
    assert record_matches_child(targeted, "Alva Example")
    assert record_matches_child(targeted, "Alva")
    assert not record_matches_child(targeted, "Bo Example")
    assert record_matches_child(general, "Bo Example")
    assert record_matches_child({"data": {"children": [{"id": 0}]}}, "Bo Example")
