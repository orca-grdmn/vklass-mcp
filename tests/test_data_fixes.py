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
    assert not record_matches_child(targeted, "Bo Example")
    assert record_matches_child(general, "Bo Example")
    assert record_matches_child({"data": {"children": [{"id": 0}]}}, "Bo Example")


def _news_page(articles: list[dict[str, object]], initial: int) -> str:
    import json as _json

    payload = _json.dumps({"initialNewsId": initial, "newsArticles": articles})
    view = "common/views/shared/display-templates/news-feed-model/news-feed-model"
    return (
        "<html><body><nav>Vklass Nyheter Sök och filtrera Återställ</nav>"
        "<vkau-news-article></vkau-news-article>"
        f"<script>enhanceServerHtml('FAKEABCD', '{view}', '{payload}');</script>"
        "</body></html>"
    )


def test_news_article_is_read_from_embedded_json_not_page_chrome() -> None:
    from vklass_mcp.parsers import parse_news_article

    page = _news_page(
        [
            {"id": 111, "title": "Other", "text": "<p>Not this one</p>"},
            {
                "id": 222,
                "title": "Veckobrev v50",
                "publishDate": "2026-12-11",
                "introText": "Kort intro",
                "text": "<p>Hej! Detta är veckobrevet.</p>",
                "files": [
                    {
                        "nameWithExtension": "veckobrev.pdf",
                        "extension": ".pdf",
                        "url": "https://files.vklass.se/fake/abc?token=secret",
                    }
                ],
            },
        ],
        initial=222,
    )

    article = parse_news_article(page, "222")

    assert article is not None
    assert article["body_text"] == "Hej! Detta är veckobrevet."
    assert "Sök och filtrera" not in article["body_text"]
    assert article["files"] == [
        {
            "name": "veckobrev.pdf",
            "extension": ".pdf",
            "url": "https://files.vklass.se/fake/abc",
        }
    ]


def test_news_article_falls_back_to_intro_when_text_is_empty() -> None:
    from vklass_mcp.parsers import parse_news_article

    page = _news_page([{"id": 5, "title": "Brev", "introText": "Se bifogad fil", "text": ""}], 5)
    article = parse_news_article(page, "5")
    assert article is not None and article["body_text"] == "Se bifogad fil"


def test_news_article_unknown_layout_returns_none() -> None:
    from vklass_mcp.parsers import parse_news_article

    assert parse_news_article("<html><body>menu only</body></html>", "5") is None
    assert parse_news_article(_news_page([{"id": 1}], 1), "2") is None


def test_news_child_filter_uses_exact_first_names() -> None:
    ali = {"data": {"children": [{"id": 0, "value": "0", "firstName": "Ali", "name": "Ali"}]}}
    assert record_matches_child(ali, "Ali Example")
    assert record_matches_child(ali, "Example Ali")  # surname-first ward names
    assert not record_matches_child(ali, "Alice Example")  # no prefix matches
    full = {"data": {"children": [{"id": 0, "name": "Alva Example"}]}}
    assert record_matches_child(full, "Alva Example")
    assert not record_matches_child(full, "Alva Other")
