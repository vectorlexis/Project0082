from __future__ import annotations

from datetime import date
from typing import Any

import httpx

from app.models.legal import LegalSource
from app.services.content_extraction import (
    html_to_markdown,
    plain_text_to_markdown,
    validate_extracted_content,
    xml_to_text_markdown,
)
from app.services.legal_monitor import ParsedLegalItem, generate_document_key


class FederalRegisterParser:
    def __init__(self, source: LegalSource):
        self.source = source
        self.keywords = [item.lower() for item in (source.keywords_json or [])]
        self.base_url = source.base_url.rstrip("/")

    def fetch(
        self, start_date: date | None = None, end_date: date | None = None
    ) -> list[ParsedLegalItem]:
        params: dict[str, Any] = {
            "per_page": 100,
            "order": "newest",
            "fields[]": [
                "document_number",
                "title",
                "type",
                "abstract",
                "publication_date",
                "effective_on",
                "agencies",
                "html_url",
                "pdf_url",
                "json_url",
                "raw_text_url",
                "full_text_xml_url",
            ],
        }
        if start_date:
            params["conditions[publication_date][gte]"] = start_date.isoformat()
        if end_date:
            params["conditions[publication_date][lte]"] = end_date.isoformat()
        with httpx.Client(timeout=60, follow_redirects=True) as client:
            response = client.get(f"{self.base_url}/documents.json", params=params)
            response.raise_for_status()
            payload = response.json()
            results = payload.get("results", [])
            items: list[ParsedLegalItem] = []
            for doc in results:
                if not self._matches(doc):
                    continue
                raw_content, text, markdown, fetched_url, content_status, content_error = (
                    self._fetch_best_content(client, doc)
                )
                html_url = doc.get("html_url")
                agencies = ", ".join(
                    agency.get("name", "") for agency in doc.get("agencies", []) if agency.get("name")
                )
                official_url = doc.get("html_url") or doc.get("pdf_url") or doc.get("json_url")
                key = generate_document_key(
                    self.source.jurisdiction,
                    self.source.authority,
                    doc.get("document_number"),
                    official_url,
                    doc.get("title"),
                    doc.get("publication_date"),
                )
                items.append(
                    ParsedLegalItem(
                        document_key=key,
                        title=doc.get("title") or "Untitled Federal Register document",
                        document_type=doc.get("type") or "unknown",
                        official_url=official_url,
                        html_url=html_url,
                        pdf_url=doc.get("pdf_url"),
                        published_date=doc.get("publication_date"),
                        effective_date=doc.get("effective_on"),
                        agency_names_text=agencies,
                        abstract=doc.get("abstract"),
                        raw_metadata=doc,
                        raw_content=raw_content,
                        markdown=markdown,
                        content_text=text,
                        content_status=content_status,
                        content_error=content_error,
                        fetched_content_url=fetched_url,
                    )
                )
        return items

    def _matches(self, doc: dict[str, Any]) -> bool:
        haystack = " ".join(
            [
                str(doc.get("title") or ""),
                str(doc.get("abstract") or ""),
                " ".join(agency.get("name", "") for agency in doc.get("agencies", [])),
            ]
        ).lower()
        return any(keyword in haystack for keyword in self.keywords)

    def _fetch_best_content(
        self, client: httpx.Client, doc: dict[str, Any]
    ) -> tuple[str | None, str, str, str | None, str, str | None]:
        candidates = [
            ("xml", doc.get("full_text_xml_url")),
            ("text", doc.get("raw_text_url")),
            ("html", doc.get("html_url")),
        ]
        errors: list[str] = []
        for content_type, url in candidates:
            if not url:
                continue
            try:
                response = client.get(url)
                response.raise_for_status()
                raw = response.text
                if content_type == "xml":
                    text, markdown = xml_to_text_markdown(raw, doc.get("title"))
                elif content_type == "text":
                    if raw.lstrip().lower().startswith("<html"):
                        text, markdown = html_to_markdown(raw, url)
                    else:
                        text, markdown = plain_text_to_markdown(raw, doc.get("title"))
                else:
                    text, markdown = html_to_markdown(raw, url)
                is_valid, validation_error = validate_extracted_content(text, markdown)
                if is_valid:
                    return raw, text, markdown, url, "ready", None
                errors.append(f"{url}: {validation_error}")
            except Exception as exc:
                errors.append(f"{url}: {exc}")
        abstract = doc.get("abstract") or ""
        return None, abstract, abstract, None, "metadata_only", "; ".join(errors) or "未抓取到正文。"
