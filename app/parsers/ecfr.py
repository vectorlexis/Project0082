from __future__ import annotations

from datetime import date

import httpx

from app.models.legal import LegalSource
from app.services.content_extraction import validate_extracted_content, xml_to_text_markdown
from app.services.legal_monitor import ParsedLegalItem, generate_document_key


EAR_PART_URLS = {
    "734": "https://www.ecfr.gov/current/title-15/subtitle-B/chapter-VII/subchapter-C/part-734",
    "736": "https://www.ecfr.gov/current/title-15/subtitle-B/chapter-VII/subchapter-C/part-736",
    "740": "https://www.ecfr.gov/current/title-15/subtitle-B/chapter-VII/subchapter-C/part-740",
    "742": "https://www.ecfr.gov/current/title-15/subtitle-B/chapter-VII/subchapter-C/part-742",
    "744": "https://www.ecfr.gov/current/title-15/subtitle-B/chapter-VII/subchapter-C/part-744",
    "744-supp-4": "https://www.ecfr.gov/current/title-15/subtitle-B/chapter-VII/subchapter-C/part-744/appendix-Supplement%20No.%204%20to%20Part%20744",
    "746": "https://www.ecfr.gov/current/title-15/subtitle-B/chapter-VII/subchapter-C/part-746",
    "772": "https://www.ecfr.gov/current/title-15/subtitle-B/chapter-VII/subchapter-C/part-772",
    "774": "https://www.ecfr.gov/current/title-15/subtitle-B/chapter-VII/subchapter-C/part-774",
}


class ECFRParser:
    def __init__(self, source: LegalSource):
        self.source = source

    def fetch(
        self, start_date: date | None = None, end_date: date | None = None
    ) -> list[ParsedLegalItem]:
        items: list[ParsedLegalItem] = []
        with httpx.Client(timeout=90, follow_redirects=True) as client:
            issue_date = self._latest_title_15_issue_date(client)
            for part, url in EAR_PART_URLS.items():
                api_part = part.split("-")[0]
                content_url = (
                    f"{self.source.base_url.rstrip('/')}/api/versioner/v1/full/"
                    f"{issue_date}/title-15.xml?part={api_part}"
                )
                response = client.get(content_url)
                response.raise_for_status()
                xml_text = response.text
                title = f"eCFR Title 15 EAR Part {part}"
                text, markdown = xml_to_text_markdown(xml_text, title)
                is_valid, content_error = validate_extracted_content(text, markdown)
                key = generate_document_key(
                    self.source.jurisdiction,
                    self.source.authority,
                    part,
                    url,
                    title,
                    None,
                )
                items.append(
                    ParsedLegalItem(
                        document_key=key,
                        title=title,
                        document_type="regulation",
                        official_url=url,
                        html_url=url,
                        published_date=None,
                        agency_names_text="Bureau of Industry and Security",
                        abstract=f"Current eCFR text for 15 CFR Part {part}.",
                        raw_metadata={"part": part, "url": url, "api_url": content_url, "issue_date": issue_date},
                        raw_content=xml_text,
                        markdown=markdown,
                        content_text=text,
                        content_status="ready" if is_valid else "metadata_only",
                        content_error=content_error,
                        fetched_content_url=content_url,
                    )
                )
        return items

    def _latest_title_15_issue_date(self, client: httpx.Client) -> str:
        response = client.get(f"{self.source.base_url.rstrip('/')}/api/versioner/v1/titles")
        response.raise_for_status()
        payload = response.json()
        for item in payload.get("titles", []):
            if str(item.get("number")) == "15":
                return item.get("latest_issue_date") or item.get("up_to_date_as_of")
        raise RuntimeError("eCFR API did not return Title 15 latest issue date")
