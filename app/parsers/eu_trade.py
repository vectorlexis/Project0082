from __future__ import annotations

import re
from datetime import date
from urllib.parse import urljoin

import httpx

from app.models.legal import LegalSource
from app.services.content_extraction import html_to_markdown, validate_extracted_content
from app.services.legal_monitor import ParsedLegalItem, generate_document_key

EXCLUDED_TITLE_PATTERNS = (
    "skip to main content",
    "english",
    "deutsch",
    "français",
    "español",
    "italiano",
    "polski",
    "português",
    "nederlands",
    "suomi",
    "svenska",
    "български",
    "čeština",
    "dansk",
    "eesti",
    "ελληνικά",
    "hrvatski",
    "latviešu",
    "lietuvių",
    "magyar",
    "română",
    "slovenčina",
    "slovenščina",
)


class EUTradeParser:
    def __init__(self, source: LegalSource):
        self.source = source
        self.keywords = [item.lower() for item in (source.keywords_json or [])]

    def fetch(
        self, start_date: date | None = None, end_date: date | None = None
    ) -> list[ParsedLegalItem]:
        with httpx.Client(timeout=60, follow_redirects=True) as client:
            response = client.get(self.source.base_url)
            response.raise_for_status()
            html = response.text
            links = self._extract_links(html, self.source.base_url)
            items: list[ParsedLegalItem] = []
            for title, link in links[:50]:
                if not self._matches(title, link):
                    continue
                page_html = ""
                text = title
                markdown = title
                content_status = "metadata_only"
                content_error = "未抓取到 EU Trade 正文。"
                try:
                    page_response = client.get(link)
                    page_response.raise_for_status()
                    page_html = page_response.text
                    text, markdown = html_to_markdown(page_html, link)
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
                    None,
                )
                items.append(
                    ParsedLegalItem(
                        document_key=key,
                        title=title,
                        document_type="guidance",
                        official_url=link,
                        html_url=link,
                        agency_names_text="European Commission",
                        abstract=title,
                        raw_metadata={"title": title, "link": link},
                        raw_content=page_html or html,
                        markdown=markdown,
                        content_text=text,
                        content_status=content_status,
                        content_error=content_error,
                        fetched_content_url=link,
                    )
                )
        return items

    def _extract_links(self, html: str, base_url: str) -> list[tuple[str, str]]:
        candidates = re.findall(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', html, flags=re.I | re.S)
        links: list[tuple[str, str]] = []
        for href, raw_title in candidates:
            title = re.sub(r"<[^>]+>", " ", raw_title)
            title = re.sub(r"\s+", " ", title).strip()
            if not title:
                continue
            if self._is_navigation_or_language_title(title):
                continue
            url = urljoin(base_url, href)
            lowered_url = url.lower()
            if (
                "policy.trade.ec.europa.eu" in lowered_url
                and (
                    "/news/" in lowered_url
                    or "dual-use" in lowered_url
                    or "export-control" in lowered_url
                    or "economic-security" in lowered_url
                )
            ):
                item = (title, url)
                if item not in links:
                    links.append(item)
        return links

    def _matches(self, title: str, link: str) -> bool:
        haystack = f"{title} {link}".lower()
        return any(keyword in haystack for keyword in self.keywords)

    def _is_navigation_or_language_title(self, title: str) -> bool:
        lowered = title.lower().strip()
        if lowered in EXCLUDED_TITLE_PATTERNS:
            return True
        if len(lowered) <= 12 and any(pattern in lowered for pattern in EXCLUDED_TITLE_PATTERNS):
            return True
        return False
