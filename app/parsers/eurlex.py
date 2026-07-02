from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date

import httpx

from app.models.legal import LegalSource
from app.services.content_extraction import html_to_markdown, validate_extracted_content
from app.services.legal_monitor import ParsedLegalItem, generate_document_key


class EURLexParser:
    def __init__(self, source: LegalSource):
        self.source = source
        self.keywords = [item.lower() for item in (source.keywords_json or [])]

    def fetch(
        self, start_date: date | None = None, end_date: date | None = None
    ) -> list[ParsedLegalItem]:
        with httpx.Client(timeout=60, follow_redirects=True) as client:
            response = client.get(self.source.base_url)
            response.raise_for_status()
            xml_text = response.text
            root = ET.fromstring(xml_text)
            channel_items = root.findall(".//item")
            parsed: list[ParsedLegalItem] = []
            for item in channel_items:
                title = _child_text(item, "title") or "Untitled EUR-Lex item"
                description = _child_text(item, "description")
                link = _child_text(item, "link")
                published = _child_text(item, "pubDate")
                if not self._matches(title, description):
                    continue
                html = ""
                text = description or ""
                markdown = description or ""
                content_status = "metadata_only"
                content_error = "未抓取到 EUR-Lex 正文。"
                fetched_content_url = None
                if link:
                    try:
                        fetched_content_url = link
                        html_response = client.get(link)
                        html_response.raise_for_status()
                        html = html_response.text
                        if html_response.status_code == 202 and not html:
                            content_error = "EUR-Lex 返回 HTTP 202 且正文为空，稍后重试。"
                        else:
                            text, markdown = html_to_markdown(html, link)
                            is_valid, validation_error = validate_extracted_content(text, markdown)
                            content_status = "ready" if is_valid else "metadata_only"
                            content_error = validation_error
                    except Exception as exc:
                        content_error = str(exc)
                key = generate_document_key(
                    self.source.jurisdiction,
                    self.source.authority,
                    link,
                    link,
                    title,
                    published,
                )
                parsed.append(
                    ParsedLegalItem(
                        document_key=key,
                        title=title,
                        document_type="official_journal",
                        official_url=link,
                        html_url=link,
                        published_date=published,
                        agency_names_text="EUR-Lex",
                        abstract=description,
                        raw_metadata={"title": title, "description": description, "link": link, "pubDate": published},
                        raw_content=html or xml_text,
                        markdown=markdown,
                        content_text=text,
                        content_status=content_status,
                        content_error=content_error,
                        fetched_content_url=fetched_content_url,
                    )
                )
        return parsed

    def _matches(self, title: str, description: str | None) -> bool:
        haystack = f"{title} {description or ''}".lower()
        return any(keyword in haystack for keyword in self.keywords)


def _child_text(item: ET.Element, name: str) -> str | None:
    child = item.find(name)
    return child.text.strip() if child is not None and child.text else None
