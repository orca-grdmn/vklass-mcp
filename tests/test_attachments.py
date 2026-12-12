"""Attachment download and extraction tests: in-memory files and a fake session only."""

from __future__ import annotations

import io
import json
import zipfile
from typing import Any

import pytest

from vklass_mcp.attachments import extract_text
from vklass_mcp.parsers import parse_news_attachments
from vklass_mcp.vklass.client import VklassClient, VklassResponseError


def _docx(paragraphs: list[str]) -> bytes:
    body = "".join(f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" for text in paragraphs)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", xml)
    return buffer.getvalue()


def _pdf(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % number + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for offset in offsets:
        out.write(b"%010d 00000 n \n" % offset)
    out.write(
        b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    )
    return out.getvalue()


def test_extracts_docx_paragraphs() -> None:
    result = extract_text(_docx(["Veckobrev v50", "Hej allihop!"]), "brev.docx")
    assert result == {"format": "docx", "text": "Veckobrev v50\nHej allihop!"}


def test_extracts_pdf_text() -> None:
    result = extract_text(_pdf("Veckobrev v50"), "brev.pdf", "application/pdf")
    assert result["format"] == "pdf"
    assert "Veckobrev v50" in result["text"]


def test_broken_and_unsupported_files_report_instead_of_raising() -> None:
    broken = extract_text(b"%PDF-1.4 not really a pdf", "x.pdf")
    assert broken["text"] == "" and "could not read" in broken["error"]
    image = extract_text(b"\x89PNG....", "bild.png", "image/png")
    assert image["format"] == "png" and "unsupported" in image["error"]


def test_attachment_list_keeps_full_url_and_skips_links() -> None:
    payload = json.dumps(
        {
            "newsArticles": [
                {
                    "id": 7,
                    "files": [
                        {
                            "nameWithExtension": "brev.pdf",
                            "url": "https://files.vklass.se/a.pdf?t=1",
                        },
                        {"name": "Länk", "url": "https://example.test/", "isLink": True},
                    ],
                }
            ]
        }
    )
    view = "common/views/shared/display-templates/news-feed-model/news-feed-model"
    page = f"<script>enhanceServerHtml('ABCD', '{view}', '{payload}');</script>"
    assert parse_news_attachments(page, "7") == [
        {"name": "brev.pdf", "extension": "", "url": "https://files.vklass.se/a.pdf?t=1"}
    ]


class _Content:
    def __init__(self, body: bytes) -> None:
        self._body = body

    async def iter_chunked(self, size: int):  # type: ignore[no-untyped-def]
        for start in range(0, len(self._body), size):
            yield self._body[start : start + size]


class _Response:
    def __init__(self, status: int, body: bytes = b"", headers: dict[str, str] | None = None):
        self.status = status
        self.headers = headers or {}
        self.content = _Content(body)
        self.content_length = len(body) if status == 200 else None

    async def __aenter__(self) -> _Response:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


class _Session:
    closed = False

    def __init__(self, routes: dict[str, _Response]) -> None:
        self.routes = routes
        self.requested: list[str] = []

    def get(self, url: str, **_: Any) -> _Response:
        self.requested.append(url)
        return self.routes[url]


def _client(routes: dict[str, _Response]) -> tuple[VklassClient, _Session]:
    async def ignore(_: str) -> None:
        pass

    client = VklassClient(30, ignore)
    session = _Session(routes)
    client.session = session  # type: ignore[assignment]
    client.authenticated = True
    return client, session


async def test_download_follows_redirects_within_allow_list() -> None:
    first = "https://files.vklass.se/a.pdf"
    second = "https://files.vklass.se/final/a.pdf"
    client, session = _client(
        {
            first: _Response(302, headers={"Location": "/final/a.pdf"}),
            second: _Response(200, b"%PDF data", {"Content-Type": "application/pdf; x=1"}),
        }
    )
    body, content_type = await client.download_attachment(first, 1024)
    assert body == b"%PDF data" and content_type == "application/pdf"
    assert session.requested == [first, second]


async def test_download_refuses_hosts_outside_allow_list() -> None:
    client, session = _client(
        {
            "https://files.vklass.se/a": _Response(
                302, headers={"Location": "https://evil.invalid/a"}
            )
        }
    )
    with pytest.raises(VklassResponseError, match="evil.invalid is not allow-listed"):
        await client.download_attachment("https://files.vklass.se/a", 1024)
    assert session.requested == ["https://files.vklass.se/a"]
    for url in (
        "http://files.vklass.se/a",
        "https://files.vklass.se:8443/a",
        "https://custodian.vklass.se/a",
    ):
        with pytest.raises(VklassResponseError):
            await client.download_attachment(url, 1024)


async def test_download_enforces_size_limit_and_access_errors() -> None:
    client, _ = _client(
        {
            "https://files.vklass.se/big": _Response(200, b"x" * 2048),
            "https://files.vklass.se/denied": _Response(403),
        }
    )
    with pytest.raises(VklassResponseError, match="size limit"):
        await client.download_attachment("https://files.vklass.se/big", 1024)
    with pytest.raises(VklassResponseError, match="refused access"):
        await client.download_attachment("https://files.vklass.se/denied", 1024)
    assert client.authenticated  # an attachment 403 does not end the Vklass session
