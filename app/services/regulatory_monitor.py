from __future__ import annotations

import difflib
import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urljoin, urlparse

import html2text
import requests
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.change_event import ChangeEvent
from app.models.legal import LegalDocument, LegalDocumentVersion, LegalFetchRun, LegalSource
from app.services.content_extraction import validate_extracted_content
from app.services.normalization import stable_json_hash, stable_text_hash
from app.services.regulatory_analysis import analyze_regulatory_document
from app.services.run_log import record_run_log

logger = logging.getLogger(__name__)

REGULATORY_COLLECTION = "regulatory"
LEGACY_COLLECTION = "legacy_legal"
OLD_LEGAL_PARSERS = {"federal_register", "ecfr", "eurlex", "eu_trade"}
REGULATORY_SOURCE_NAMES = {"bis", "ofac", "eu_trade"}


@dataclass(slots=True)
class RegulatoryItem:
    document_key: str
    title: str
    source_code: str
    document_type: str
    official_url: str | None
    published_date: str | None
    published_date_iso: str | None
    source_tags: dict[str, Any]
    normalized_tags: list[str]
    abstract: str | None = None
    raw_metadata: dict[str, Any] | None = None
    raw_content: str | None = None
    markdown: str | None = None
    content_text: str | None = None
    content_status: str = "ready"
    content_error: str | None = None
    fetched_content_url: str | None = None


class RegulatoryParser(Protocol):
    def fetch(self) -> list[RegulatoryItem]:
        ...


@dataclass(slots=True)
class RegulatoryRunResult:
    source_id: str
    status: str
    items_seen: int
    items_added: int
    items_updated: int
    error_message: str | None = None


def seed_default_regulatory_sources(db: Session) -> None:
    old_source_ids = [
        row[0]
        for row in db.query(LegalSource.id)
        .filter(LegalSource.parser_name.in_(OLD_LEGAL_PARSERS))
        .all()
    ]
    db.query(LegalSource).filter(LegalSource.parser_name.in_(OLD_LEGAL_PARSERS)).update(
        {LegalSource.enabled: False, LegalSource.collection: LEGACY_COLLECTION},
        synchronize_session=False,
    )
    if old_source_ids:
        db.query(LegalDocument).filter(LegalDocument.source_id.in_(old_source_ids)).update(
            {LegalDocument.collection: LEGACY_COLLECTION},
            synchronize_session=False,
        )
    db.query(LegalDocument).filter(
        (LegalDocument.collection.is_(None)) | (LegalDocument.collection != REGULATORY_COLLECTION)
    ).update({LegalDocument.collection: LEGACY_COLLECTION}, synchronize_session=False)

    defaults = [
        {
            "collection": REGULATORY_COLLECTION,
            "jurisdiction": "US",
            "authority": "BIS",
            "name": "BIS News and Enforcement Monitor",
            "source_type": "html",
            "base_url": "https://www.bis.gov",
            "parser_name": "bis",
            "keywords_json": [],
        },
        {
            "collection": REGULATORY_COLLECTION,
            "jurisdiction": "US",
            "authority": "OFAC",
            "name": "OFAC Recent Actions Monitor",
            "source_type": "html",
            "base_url": "https://ofac.treasury.gov",
            "parser_name": "ofac",
            "keywords_json": [],
        },
        {
            "collection": REGULATORY_COLLECTION,
            "jurisdiction": "EU",
            "authority": "EU Trade and Economic Security",
            "name": "EU Trade China News Monitor",
            "source_type": "html",
            "base_url": "https://policy.trade.ec.europa.eu",
            "parser_name": "eu_trade_news",
            "keywords_json": ["China"],
        },
    ]
    for item in defaults:
        source = (
            db.query(LegalSource)
            .filter(
                LegalSource.collection == REGULATORY_COLLECTION,
                LegalSource.parser_name == item["parser_name"],
            )
            .first()
        )
        if source:
            for key, value in item.items():
                setattr(source, key, value)
            source.enabled = True
            source.fetch_interval_minutes = 1440
        else:
            db.add(LegalSource(enabled=True, fetch_interval_minutes=1440, **item))
    db.commit()


def run_enabled_regulatory_sources(
    db: Session,
    source_name: str | None = None,
    data_dir: Path | None = None,
    run_llm: bool = True,
) -> list[RegulatoryRunResult]:
    seed_default_regulatory_sources(db)
    parser_name = _source_name_to_parser(source_name) if source_name else None
    query = db.query(LegalSource).filter(
        LegalSource.collection == REGULATORY_COLLECTION,
        LegalSource.enabled.is_(True),
    )
    if parser_name:
        query = query.filter(LegalSource.parser_name == parser_name)
    return [
        run_regulatory_source_monitor(db, source, data_dir=data_dir, run_llm=run_llm)
        for source in query.order_by(LegalSource.name).all()
    ]


def run_regulatory_source_monitor(
    db: Session,
    source: LegalSource,
    data_dir: Path | None = None,
    run_llm: bool = True,
) -> RegulatoryRunResult:
    run = LegalFetchRun(source_id=source.id, status="success")
    db.add(run)
    db.commit()
    added = updated = seen = 0
    try:
        parser = build_regulatory_parser(source)
        items = parser.fetch()
        seen = len(items)
        for item in items:
            status = upsert_regulatory_document(db, source, item, data_dir=data_dir, run_llm=run_llm)
            if status == "added":
                added += 1
            elif status == "updated":
                updated += 1
        if isinstance(parser, BISRegulatoryParser):
            _record_removed_bis_enforcement_items(db, source, parser.enforcement_current_by_page, data_dir)
        run.status = "success"
        run.items_seen = seen
        run.items_added = added
        run.items_updated = updated
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
        return RegulatoryRunResult(source.id, "success", seen, added, updated)
    except Exception as exc:
        logger.exception("Regulatory source monitor failed for %s", source.name)
        db.rollback()
        run.status = "failed"
        run.items_seen = seen
        run.items_added = added
        run.items_updated = updated
        run.error_message = str(exc)
        run.finished_at = datetime.now(timezone.utc)
        db.add(run)
        db.commit()
        record_run_log(
            db,
            "regulatory_monitor",
            "failed",
            str(exc),
            related_table="legal_sources",
            related_id=source.id,
            details={"source": source.name, "parser": source.parser_name},
        )
        return RegulatoryRunResult(source.id, "failed", seen, added, updated, str(exc))


def upsert_regulatory_document(
    db: Session,
    source: LegalSource,
    item: RegulatoryItem,
    data_dir: Path | None = None,
    run_llm: bool = True,
) -> str:
    base_data_dir = data_dir or get_settings().resolved_data_dir()
    content_text = item.content_text or item.abstract or _markdown_to_text(item.markdown or "")
    markdown = item.markdown or content_text
    content_status = item.content_status or "ready"
    content_error = item.content_error
    if content_status == "ready":
        is_valid, validation_error = validate_extracted_content(content_text, markdown)
        if not is_valid:
            content_status = "metadata_only"
            content_error = validation_error
    content_length = max(len(content_text or ""), len(markdown or ""))
    if content_status == "ready":
        content_hash = stable_text_hash((content_text or "") + "\n" + (markdown or ""))
        markdown_to_write = markdown
    else:
        content_hash = stable_json_hash(
            {
                "document_key": item.document_key,
                "status": content_status,
                "error": content_error,
                "metadata": item.raw_metadata,
            }
        )
        markdown_to_write = None
        content_text = item.abstract or content_text or ""
    raw_path, markdown_path = _write_regulatory_files(
        base_data_dir, source, item, content_hash, markdown_to_write
    )

    existing = db.execute(
        select(LegalDocument).where(LegalDocument.document_key == item.document_key)
    ).scalars().first()
    if existing is None:
        document = LegalDocument(
            source_id=source.id,
            collection=REGULATORY_COLLECTION,
            jurisdiction=source.jurisdiction,
            authority=source.authority,
            document_key=item.document_key,
            title=item.title,
            document_type=item.document_type,
            official_url=item.official_url,
            html_url=item.official_url,
            published_date=item.published_date,
            published_date_iso=item.published_date_iso,
            agency_names_text=source.authority,
            abstract=item.abstract,
            source_tags_json=item.source_tags,
            normalized_tags_json=item.normalized_tags,
            raw_metadata_json=item.raw_metadata,
            raw_file_path=str(raw_path),
            markdown_path=str(markdown_path) if markdown_path else None,
            content_text=content_text,
            content_hash=content_hash,
            content_status=content_status,
            content_error=content_error,
            content_length=content_length,
            fetched_content_url=item.fetched_content_url or item.official_url,
        )
        db.add(document)
        db.flush()
        db.add(
            LegalDocumentVersion(
                document_id=document.id,
                version_no=1,
                content_hash=content_hash,
                raw_file_path=str(raw_path),
                markdown_path=str(markdown_path) if markdown_path else None,
                diff_text=None,
            )
        )
        _add_regulatory_event(db, "regulatory_item_added", "medium", document, "New regulatory item found.")
        db.commit()
        db.refresh(document)
        if content_status != "ready":
            record_run_log(
                db,
                "regulatory_content",
                content_status,
                content_error or "Regulatory item saved without usable full text.",
                related_table="legal_documents",
                related_id=document.id,
                path=str(raw_path),
                details={"title": document.title, "url": item.official_url},
            )
        if run_llm and document.content_status == "ready":
            analyze_regulatory_document(db, document)
        return "added"

    existing.last_seen_at = datetime.now(timezone.utc)
    if existing.content_hash == content_hash:
        _refresh_regulatory_metadata(existing, source, item, raw_path, markdown_path, content_status, content_error, content_length)
        db.commit()
        return "unchanged"

    old_text = existing.content_text or ""
    diff_text = "\n".join(
        difflib.unified_diff(
            old_text.splitlines(),
            (content_text or "").splitlines(),
            fromfile="previous",
            tofile="current",
            lineterm="",
        )
    )
    _refresh_regulatory_metadata(existing, source, item, raw_path, markdown_path, content_status, content_error, content_length)
    existing.content_text = content_text
    existing.content_hash = content_hash
    version_no = (
        db.query(LegalDocumentVersion)
        .filter(LegalDocumentVersion.document_id == existing.id)
        .count()
        + 1
    )
    db.add(
        LegalDocumentVersion(
            document_id=existing.id,
            version_no=version_no,
            content_hash=content_hash,
            raw_file_path=str(raw_path),
            markdown_path=str(markdown_path) if markdown_path else None,
            diff_text=diff_text[:50000],
        )
    )
    _add_regulatory_event(db, "regulatory_item_updated", "high", existing, "Regulatory item content changed.")
    db.commit()
    db.refresh(existing)
    if content_status != "ready":
        record_run_log(
            db,
            "regulatory_content",
            content_status,
            content_error or "Regulatory item updated without usable full text.",
            related_table="legal_documents",
            related_id=existing.id,
            path=str(raw_path),
            details={"title": existing.title, "url": item.official_url},
        )
    if run_llm and existing.content_status == "ready":
        analyze_regulatory_document(db, existing)
    return "updated"


def build_regulatory_parser(source: LegalSource) -> RegulatoryParser:
    if source.parser_name == "bis":
        return BISRegulatoryParser(source)
    if source.parser_name == "ofac":
        return OFACRegulatoryParser(source)
    if source.parser_name == "eu_trade_news":
        return EUTradeRegulatoryParser(source)
    raise ValueError(f"Unknown regulatory parser: {source.parser_name}")


class BISRegulatoryParser:
    base_url = "https://www.bis.gov"
    listing_page = "/news-updates"
    enforcement_pages = [
        {
            "name": "Export Violations",
            "path": "/enforcement/settlement-and-administrative-documents/view-export-violations",
            "key": "export_violations",
        },
        {
            "name": "Charging Letters",
            "path": "/enforcement/settlement-and-administrative-documents/view-charging-letters",
            "key": "charging_letters",
        },
        {
            "name": "Policy Memos",
            "path": "/enforcement/enforcement-guidance-and-resources/see-policy-memos",
            "key": "policy_memos",
        },
        {
            "name": "Russia and Belarus Export Controls",
            "path": "/enforcement/enforcement-guidance-and-resources/see-russia-and-belarus-export-controls",
            "key": "russia_belarus",
        },
    ]

    def __init__(self, source: LegalSource):
        self.source = source
        self.timeout = 30
        self.request_delay_seconds = 1
        self.enforcement_current_by_page: dict[str, set[str]] = {}

    def fetch(self) -> list[RegulatoryItem]:
        session = _session("BIS-News-Monitor/1.0 (Research Use)")
        build_id = self._get_build_id(session)
        try:
            page_props = self._fetch_listing_data(session, build_id) if build_id else self._fetch_listing_from_html(session)[0]
        except Exception:
            page_props, build_id = self._fetch_listing_from_html(session)
        items = [
            item
            for article in self._extract_articles(page_props)
            if (item := self._article_to_item(article)) is not None
        ]
        if build_id:
            items.extend(self._fetch_enforcement_items(session, build_id))
        return items

    def _get_build_id(self, session: requests.Session) -> str | None:
        response = session.get(f"{self.base_url}{self.listing_page}", timeout=self.timeout)
        response.raise_for_status()
        return _extract_build_id(response.text)

    def _fetch_listing_data(self, session: requests.Session, build_id: str) -> dict[str, Any]:
        response = session.get(
            f"{self.base_url}/_next/data/{build_id}/en{self.listing_page}.json",
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json().get("pageProps", {})

    def _fetch_listing_from_html(self, session: requests.Session) -> tuple[dict[str, Any], str | None]:
        response = session.get(f"{self.base_url}{self.listing_page}", timeout=self.timeout)
        response.raise_for_status()
        match = re.search(r'<script\s+id="__NEXT_DATA__"[^>]*>(.*?)</script>', response.text)
        if not match:
            raise RuntimeError("Could not find __NEXT_DATA__ in BIS listing HTML")
        data = json.loads(match.group(1))
        return data.get("props", {}).get("pageProps", {}), _extract_build_id(response.text)

    def _extract_articles(self, page_props: dict[str, Any]) -> list[dict[str, Any]]:
        articles: list[dict[str, Any]] = []
        for item in page_props.get("pressReleaseTeasers", []) or []:
            articles.append(_normalize_bis_article(item, "press_release"))
        for item in page_props.get("speeches", page_props.get("speechTeasers", [])) or []:
            articles.append(_normalize_bis_article(item, "speech"))
        return articles

    def _article_to_item(self, article: dict[str, Any]) -> RegulatoryItem | None:
        published_raw = article["published"] or article["created"]
        date_iso = parse_bis_date(published_raw)
        official_url = _absolute_bis_url(article.get("external_link") or article["path"])
        if not _is_bis_hosted_url(official_url):
            logger.info("Skipping external BIS listing item: %s (%s)", article["title"], official_url)
            return None
        body_md = html_to_markdown(article["html"])
        source_tags = {
            "source": "BIS",
            "content_type": article["content_type"],
            "uuid": article.get("uuid"),
            "topics": article.get("topics", []),
            "learn_support_topics": article.get("learn_support_topics", []),
            "country_tag": article.get("country_tag"),
        }
        if article.get("pdf"):
            source_tags["pdf_url"] = article["pdf"].get("url")
            source_tags["pdf_name"] = article["pdf"].get("name")
        markdown = _markdown_with_frontmatter(
            title=article["title"],
            date=date_iso or published_raw,
            source_tags=source_tags,
            url=official_url,
            body=body_md,
        )
        key = _document_key("bis", article.get("uuid") or article.get("id"), official_url, article["title"], date_iso)
        normalized = normalize_tags("bis", self.source, date_iso, source_tags)
        return RegulatoryItem(
            document_key=key,
            title=article["title"] or "Untitled BIS item",
            source_code="bis",
            document_type=article["content_type"],
            official_url=official_url,
            published_date=date_iso or published_raw,
            published_date_iso=date_iso,
            source_tags=source_tags,
            normalized_tags=normalized,
            abstract=article.get("summary") or article["title"],
            raw_metadata=article,
            raw_content=article.get("html"),
            markdown=markdown,
            content_text=_markdown_to_text(markdown),
            fetched_content_url=official_url,
        )

    def _fetch_enforcement_items(self, session: requests.Session, build_id: str) -> list[RegulatoryItem]:
        results: list[RegulatoryItem] = []
        for page in self.enforcement_pages:
            json_data: dict[str, Any] = {"pageProps": {}}
            html_content = ""
            try:
                response = session.get(
                    f"{self.base_url}/_next/data/{build_id}/en{page['path']}.json",
                    timeout=self.timeout,
                )
                response.raise_for_status()
                json_data = response.json()
            except Exception as exc:
                logger.warning("Could not fetch BIS enforcement JSON for %s: %s", page["name"], exc)
            try:
                response = session.get(f"{self.base_url}{page['path']}", timeout=self.timeout)
                response.raise_for_status()
                html_content = response.text
            except Exception as exc:
                logger.warning("Could not fetch BIS enforcement HTML for %s: %s", page["name"], exc)
            current_items = _extract_bis_enforcement_items(json_data, html_content, self.base_url)
            self.enforcement_current_by_page[page["key"]] = {item["url"] for item in current_items}
            for item in current_items:
                source_tags = {
                    "source": "BIS",
                    "content_type": "enforcement_item",
                    "page_name": page["name"],
                    "page_key": page["key"],
                    "item_type": item.get("type"),
                }
                markdown = _markdown_with_frontmatter(
                    title=item["title"],
                    date=parse_bis_date(item.get("published")) or item.get("published") or "",
                    source_tags=source_tags,
                    url=item["url"],
                    body=f"**BIS Enforcement Page:** {page['name']}\n\n**URL:** {item['url']}",
                )
                date_iso = parse_bis_date(item.get("published"))
                results.append(
                    RegulatoryItem(
                        document_key=_document_key("bis_enforcement", item["url"], item["url"], item["title"], date_iso),
                        title=item["title"],
                        source_code="bis",
                        document_type="enforcement_item",
                        official_url=item["url"],
                        published_date=date_iso or item.get("published") or "",
                        published_date_iso=date_iso,
                        source_tags=source_tags,
                        normalized_tags=normalize_tags("bis", self.source, date_iso, source_tags),
                        abstract=f"BIS enforcement page item from {page['name']}.",
                        raw_metadata={**item, "page": page},
                        raw_content=html_content,
                        markdown=markdown,
                        content_text=_markdown_to_text(markdown),
                        content_status="metadata_only",
                        content_error="BIS enforcement page item metadata only.",
                        fetched_content_url=item["url"],
                    )
                )
            time.sleep(self.request_delay_seconds)
        return results


class OFACRegulatoryParser:
    base_url = "https://ofac.treasury.gov"
    listing_page = "/recent-actions"

    def __init__(self, source: LegalSource):
        self.source = source
        self.timeout = 30
        self.initial_pages = 5
        self.request_delay_seconds = 1

    def fetch(self) -> list[RegulatoryItem]:
        session = _session("OFAC-News-Monitor/1.0 (Research Use)")
        all_items: list[dict[str, Any]] = []
        for page_num in range(self.initial_pages):
            response = session.get(
                f"{self.base_url}{self.listing_page}?page={page_num}",
                timeout=self.timeout,
            )
            response.raise_for_status()
            page_items = _parse_ofac_items(response.text)
            all_items.extend(page_items)
            if len(page_items) < 10:
                break
            time.sleep(self.request_delay_seconds)
        results: list[RegulatoryItem] = []
        for item in all_items:
            detail_html = ""
            content = ""
            try:
                detail_response = session.get(item["url"], timeout=self.timeout)
                detail_response.raise_for_status()
                detail_html = detail_response.text
                content = _parse_ofac_detail(detail_html)
            except Exception as exc:
                logger.warning("Could not fetch OFAC detail %s: %s", item["url"], exc)
            date_iso = parse_ofac_date(item["date"])
            source_tags = {
                "source": "OFAC",
                "content_type": "recent_action",
                "category": item["category"],
                "category_url": item["category_url"],
            }
            body = content or item["title"]
            markdown = _markdown_with_frontmatter(
                title=item["title"],
                date=date_iso or item["date"],
                source_tags=source_tags,
                url=item["url"],
                body=body,
            )
            results.append(
                RegulatoryItem(
                    document_key=_document_key("ofac", item["url"], item["url"], item["title"], date_iso),
                    title=item["title"],
                    source_code="ofac",
                    document_type="recent_action",
                    official_url=item["url"],
                    published_date=item["date"],
                    published_date_iso=date_iso,
                    source_tags=source_tags,
                    normalized_tags=normalize_tags("ofac", self.source, date_iso, source_tags),
                    abstract=item["category"],
                    raw_metadata=item,
                    raw_content=detail_html,
                    markdown=markdown,
                    content_text=_markdown_to_text(markdown),
                    fetched_content_url=item["url"],
                )
            )
        return results


class EUTradeRegulatoryParser:
    base_url = "https://policy.trade.ec.europa.eu"
    listing_page = "/news_en?f[0]=eu_trade_relationships_by_country_region_eu_trade_relationships_by_country_region:24"

    def __init__(self, source: LegalSource):
        self.source = source
        self.timeout = 30
        self.max_pages = 10
        self.request_delay_seconds = 1
        self.filter_country = "China"

    def fetch(self) -> list[RegulatoryItem]:
        session = _session("EU-Trade-Monitor/1.0 (Research Use)")
        all_items: list[dict[str, Any]] = []
        for page_num in range(self.max_pages):
            response = session.get(
                f"{self.base_url}{self.listing_page}&page={page_num}",
                timeout=self.timeout,
            )
            response.raise_for_status()
            items = _parse_eu_trade_items(response.text, self.filter_country, self.base_url)
            all_items.extend(items)
            if len(items) < 10:
                break
            time.sleep(self.request_delay_seconds)
        results: list[RegulatoryItem] = []
        for item in all_items:
            detail_html = ""
            content = ""
            try:
                detail_response = session.get(item["url"], timeout=self.timeout)
                detail_response.raise_for_status()
                detail_html = detail_response.text
                content = _parse_eu_trade_detail(detail_html)
            except Exception as exc:
                logger.warning("Could not fetch EU Trade detail %s: %s", item["url"], exc)
            date_iso = parse_eu_trade_date(item["date"])
            source_tags = {
                "source": "EU Trade",
                "content_type": "news",
                "news_type": item["news_type"],
                "country_region": item["country_region"],
            }
            body = "\n\n".join(part for part in [item.get("summary"), content] if part)
            markdown = _markdown_with_frontmatter(
                title=item["title"],
                date=date_iso or item["date"],
                source_tags=source_tags,
                url=item["url"],
                body=body or item["title"],
            )
            results.append(
                RegulatoryItem(
                    document_key=_document_key("eu_trade", item["url"], item["url"], item["title"], date_iso),
                    title=item["title"],
                    source_code="eu_trade",
                    document_type="news",
                    official_url=item["url"],
                    published_date=item["date"],
                    published_date_iso=date_iso,
                    source_tags=source_tags,
                    normalized_tags=normalize_tags("eu_trade", self.source, date_iso, source_tags),
                    abstract=item.get("summary") or item["news_type"],
                    raw_metadata=item,
                    raw_content=detail_html,
                    markdown=markdown,
                    content_text=_markdown_to_text(markdown),
                    fetched_content_url=item["url"],
                )
            )
        return results


def normalize_tags(
    source_code: str,
    source: LegalSource,
    date_iso: str | None,
    source_tags: dict[str, Any],
) -> list[str]:
    tags = {
        f"source:{source_code}",
        f"jurisdiction:{source.jurisdiction}",
        f"authority:{_tag_value(source.authority)}",
    }
    if date_iso:
        tags.add(f"date:{date_iso}")
    else:
        tags.add("date_unparsed")
    content_type = source_tags.get("content_type")
    if content_type:
        tags.add(f"content_type:{_tag_value(str(content_type))}")
    for key, value in source_tags.items():
        if key in {"uuid", "url", "path", "pdf_url", "pdf_name", "category_url"}:
            continue
        if isinstance(value, list):
            for item in value:
                if item:
                    tags.add(f"{_tag_value(key)}:{_tag_value(str(item))}")
        elif value:
            tags.add(f"{_tag_value(key)}:{_tag_value(str(value))}")
    return sorted(tags)


def parse_bis_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date().isoformat()
    except Exception:
        pass
    if re.match(r"^\d{4}-\d{2}-\d{2}$", value):
        return value
    return None


def parse_ofac_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.strptime(value.strip(), "%B %d, %Y").date().isoformat()
    except Exception:
        return None


def parse_eu_trade_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.strptime(value.strip(), "%d %B %Y").date().isoformat()
    except Exception:
        return None


def _source_name_to_parser(source_name: str | None) -> str | None:
    if not source_name or source_name == "all":
        return None
    mapping = {"bis": "bis", "ofac": "ofac", "eu_trade": "eu_trade_news"}
    if source_name not in mapping:
        raise ValueError(f"Unknown regulatory source: {source_name}")
    return mapping[source_name]


def _refresh_regulatory_metadata(
    existing: LegalDocument,
    source: LegalSource,
    item: RegulatoryItem,
    raw_path: Path,
    markdown_path: Path | None,
    content_status: str,
    content_error: str | None,
    content_length: int,
) -> None:
    existing.source_id = source.id
    existing.collection = REGULATORY_COLLECTION
    existing.jurisdiction = source.jurisdiction
    existing.authority = source.authority
    existing.title = item.title
    existing.document_type = item.document_type
    existing.official_url = item.official_url
    existing.html_url = item.official_url
    existing.published_date = item.published_date
    existing.published_date_iso = item.published_date_iso
    existing.agency_names_text = source.authority
    existing.abstract = item.abstract
    existing.source_tags_json = item.source_tags
    existing.normalized_tags_json = item.normalized_tags
    existing.raw_metadata_json = item.raw_metadata
    existing.raw_file_path = str(raw_path)
    existing.markdown_path = str(markdown_path) if markdown_path else None
    existing.content_status = content_status
    existing.content_error = content_error
    existing.content_length = content_length
    existing.fetched_content_url = item.fetched_content_url or item.official_url


def _write_regulatory_files(
    data_dir: Path,
    source: LegalSource,
    item: RegulatoryItem,
    content_hash: str,
    markdown: str | None,
) -> tuple[Path, Path | None]:
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    source_slug = _slug(f"{source.jurisdiction}-{source.authority}-{source.parser_name}")
    raw_dir = data_dir / "regulatory" / "raw" / day / source_slug
    md_dir = data_dir / "regulatory" / "markdown" / day / source_slug
    raw_dir.mkdir(parents=True, exist_ok=True)
    md_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{item.document_key[:16]}_{content_hash[:12]}"
    raw_path = raw_dir / f"{stem}.json"
    markdown_path = md_dir / f"{stem}.md" if markdown is not None else None
    raw_payload = {
        "metadata": item.raw_metadata,
        "source_tags": item.source_tags,
        "normalized_tags": item.normalized_tags,
        "raw_content": item.raw_content,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }
    raw_path.write_text(json.dumps(raw_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if markdown_path is not None:
        markdown_path.write_text(markdown, encoding="utf-8")
    return raw_path, markdown_path


def _add_regulatory_event(
    db: Session,
    event_type: str,
    severity: str,
    document: LegalDocument,
    description: str,
) -> None:
    db.add(
        ChangeEvent(
            event_type=event_type,
            severity=severity,
            title=document.title,
            description=description,
            related_table="legal_documents",
            related_id=document.id,
            source=f"{document.jurisdiction}/{document.authority}",
            event_date=datetime.now(timezone.utc),
            metadata_json={
                "document_key": document.document_key,
                "official_url": document.official_url,
                "markdown_path": document.markdown_path,
                "tags": document.normalized_tags_json or [],
            },
        )
    )


def _record_removed_bis_enforcement_items(
    db: Session,
    source: LegalSource,
    current_by_page: dict[str, set[str]],
    data_dir: Path | None,
) -> None:
    if not current_by_page:
        return
    existing = (
        db.query(LegalDocument)
        .filter(
            LegalDocument.collection == REGULATORY_COLLECTION,
            LegalDocument.source_id == source.id,
            LegalDocument.document_type == "enforcement_item",
        )
        .all()
    )
    removed: list[LegalDocument] = []
    for document in existing:
        metadata = document.raw_metadata_json or {}
        page_key = (metadata.get("page") or {}).get("key") or (document.source_tags_json or {}).get("page_key")
        if not page_key or page_key not in current_by_page:
            continue
        if document.official_url not in current_by_page[page_key] and not metadata.get("removed_at"):
            metadata["removed_at"] = datetime.now(timezone.utc).isoformat()
            document.raw_metadata_json = metadata
            removed.append(document)
            db.add(
                ChangeEvent(
                    event_type="regulatory_enforcement_updated",
                    severity="medium",
                    title=f"BIS enforcement item removed: {document.title}",
                    description="BIS enforcement page item is no longer listed on the monitored page.",
                    related_table="legal_documents",
                    related_id=document.id,
                    source=f"{document.jurisdiction}/{document.authority}",
                    event_date=datetime.now(timezone.utc),
                    metadata_json={"official_url": document.official_url, "page_key": page_key},
                )
            )
    if removed:
        report_path = _write_bis_enforcement_report(data_dir or get_settings().resolved_data_dir(), removed)
        record_run_log(
            db,
            "regulatory_enforcement",
            "updated",
            f"Detected {len(removed)} removed BIS enforcement items.",
            path=str(report_path),
            details={"removed": [item.official_url for item in removed]},
        )
    db.commit()


def _write_bis_enforcement_report(data_dir: Path, removed: list[LegalDocument]) -> Path:
    report_dir = data_dir / "regulatory" / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / f"bis_enforcement_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.md"
    lines = [
        "# BIS Enforcement Pages Update Report",
        "",
        f"Generated: {datetime.now(timezone.utc).isoformat()}",
        "",
        "## Removed Items",
        "",
    ]
    for item in removed:
        lines.append(f"- [{item.title}]({item.official_url})")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def html_to_markdown(html_content: str) -> str:
    if not html_content:
        return ""
    converter = html2text.HTML2Text()
    converter.body_width = 0
    converter.ignore_images = False
    converter.ignore_links = False
    converter.ignore_emphasis = False
    converter.protect_links = True
    converter.unicode_snob = True
    converter.skip_internal_links = False
    converter.inline_links = True
    converter.wrap_links = False
    converter.single_line_break = False
    return _clean_markdown_noise(converter.handle(html_content))


def _clean_markdown_noise(markdown: str) -> str:
    skip_prefixes = (
        "* [ Specially Designated Nationals List",
        "* [ Consolidated Sanctions List",
        "* [ Additional Sanctions Lists",
        "* [ Search OFAC",
        "* [ Sanctions Programs",
        "* [ Recent Actions",
        "* [ OFAC License",
        "* [ Additional OFAC Resources",
        "* [ Frequently Asked Questions",
        "* [ Civil Penalties",
        "* [ OFAC Reporting",
        "* [ Selected General Licenses",
        "* [ Contact OFAC",
        "* [ All Recent Actions",
        "* [ Enforcement Actions",
        "* [ General Licenses",
        "* [ Miscellaneous",
        "* [ Regulations and Guidance",
        "* [ Sanctions List Updates",
        "Search All Recent Actions",
        "Start Date",
        "End Date",
        "Search by Year",
        "[Sign up for OFAC Recent Actions",
    )
    lines = []
    for line in markdown.splitlines():
        stripped = line.strip()
        if any(stripped.startswith(prefix) for prefix in skip_prefixes):
            continue
        lines.append(line)
    return "\n".join(lines).strip()


def _markdown_with_frontmatter(
    *,
    title: str,
    date: str | None,
    source_tags: dict[str, Any],
    url: str | None,
    body: str,
) -> str:
    frontmatter = {
        "title": title,
        "date": date or "",
        "url": url or "",
        **source_tags,
    }
    lines = ["---"]
    for key, value in frontmatter.items():
        if isinstance(value, (list, dict)):
            lines.append(f"{key}: {json.dumps(value, ensure_ascii=False)}")
        else:
            lines.append(f'{key}: "{str(value).replace(chr(34), chr(39))}"')
    lines.extend(["---", "", f"# {title}", ""])
    if date:
        lines.append(f"**Date:** {date}")
    if url:
        lines.append(f"**URL:** {url}")
    lines.extend(["", "---", "", body.strip()])
    return "\n".join(lines).strip() + "\n"


def _markdown_to_text(markdown: str) -> str:
    text = re.sub(r"^---.*?---", " ", markdown or "", flags=re.S)
    text = re.sub(r"`{3}.*?`{3}", " ", text, flags=re.S)
    text = re.sub(r"!\[[^\]]*]\([^)]+\)", " ", text)
    text = re.sub(r"\[([^\]]+)]\([^)]+\)", r"\1", text)
    text = re.sub(r"[#*_>`~-]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _document_key(
    source_code: str,
    stable_id: str | None,
    official_url: str | None,
    title: str | None,
    published_date_iso: str | None,
) -> str:
    return stable_json_hash(
        {
            "collection": REGULATORY_COLLECTION,
            "source": source_code,
            "stable_id": stable_id or "",
            "official_url": official_url or "",
            "title": title or "",
            "published_date_iso": published_date_iso or "",
        }
    )


def _normalize_bis_article(item: dict[str, Any], content_type: str) -> dict[str, Any]:
    created = item.get("created") or {}
    published = item.get("publishedOn") or created
    body = item.get("body", {}) or {}
    topics = [topic.get("name", "") for topic in item.get("newsUpdatesTopic", []) or [] if topic.get("name")]
    learn_support_topics = [
        topic.get("name", "") for topic in item.get("learnSupportTopics", []) or [] if topic.get("name")
    ]
    pdf_info = None
    pdf_data = item.get("pdfDownload")
    if pdf_data:
        media_file = pdf_data.get("mediaDocumentFile", {}) or {}
        pdf_info = {
            "name": pdf_data.get("name", ""),
            "url": media_file.get("url", ""),
            "size": media_file.get("size", 0),
        }
    return {
        "id": item.get("id", ""),
        "uuid": item.get("uuid", ""),
        "title": (item.get("title") or "").strip(),
        "path": item.get("path", ""),
        "content_type": content_type,
        "created": created.get("time", "") if created else "",
        "published": published.get("time", "") if published else "",
        "html": body.get("processed", "") if body else "",
        "summary": body.get("summary", "") if body else "",
        "topics": topics,
        "learn_support_topics": learn_support_topics,
        "external_link": item.get("externalLink"),
        "country_tag": item.get("countryTag"),
        "pdf": pdf_info,
    }


def _extract_build_id(html: str) -> str | None:
    match = re.search(r'"buildId"\s*:\s*"([^"]+)"', html)
    if match:
        return match.group(1)
    match = re.search(r"/_next/static/([a-zA-Z0-9_-]+)/", html)
    return match.group(1) if match else None


def _extract_bis_enforcement_items(
    json_data: dict[str, Any],
    html_content: str,
    base_url: str,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    page_props = json_data.get("pageProps", {})
    for news in page_props.get("recentNews", []) or []:
        title = (news.get("title") or "").strip()
        path = news.get("path", "")
        ext_link = news.get("externalLink")
        created = news.get("created", {}) or {}
        published = news.get("publishedOn", created) or {}
        url = ext_link.get("url", path) if isinstance(ext_link, dict) else ext_link or path
        if url and not str(url).startswith("http"):
            url = base_url + str(url)
        if title and url:
            items.append({"title": title, "url": url, "type": "news", "published": published.get("time", "")})
    items.extend(_extract_bis_links_from_html(html_content, base_url))
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for item in items:
        if item["url"] in seen:
            continue
        seen.add(item["url"])
        unique.append(item)
    return unique


def _extract_bis_links_from_html(html: str, base_url: str) -> list[dict[str, Any]]:
    links: list[dict[str, Any]] = []
    nav_skip_patterns = [
        "/enforcement/leadership",
        "/enforcement/voluntary-self-disclosure",
        "/disclaimer",
        "/bis-privacy",
        "/accessibility",
        "/about-bis",
        "/website-updates",
        "/warning-use",
        "email-protection",
        "twitter.com",
        "linkedin.com",
        "youtube.com",
        "commerce.gov",
        "usa.gov",
        "mailto:",
        "/external/external",
        "/regulations/",
        "/licensing/",
        "/learn-support/",
        "/news-updates",
        "/enforcement#",
        "/enforcement$",
        "/forms/email-notifications",
        "snapr.bis.gov",
    ]
    main_start = html.find("<main")
    main_end = html.find("</main>")
    content_html = html[main_start:main_end] if main_start >= 0 and main_end > main_start else html
    content_html = re.sub(r"<nav[^>]*>.*?</nav>", "", content_html, flags=re.DOTALL)
    content_html = re.sub(r"<header[^>]*>.*?</header>", "", content_html, flags=re.DOTALL)
    content_html = re.sub(r"<footer[^>]*>.*?</footer>", "", content_html, flags=re.DOTALL)
    for match in re.finditer(r'<a[^>]*href="([^"]*)"[^>]*>(.*?)</a>', content_html, re.I | re.S):
        href = match.group(1)
        text = re.sub(r"<[^>]+>", " ", match.group(2))
        text = re.sub(r"\s+", " ", text).strip()
        if not href or href.startswith("#") or href.startswith("javascript"):
            continue
        if any(skip in href for skip in nav_skip_patterns):
            continue
        if href.startswith("/"):
            full_url = base_url + href
        elif href.startswith("http"):
            full_url = href
        else:
            continue
        if not _is_bis_hosted_url(full_url):
            continue
        if not text or len(text) <= 5:
            continue
        item_type = "pdf" if ".pdf" in href.lower() else "media" if href.startswith("/media/") else "link"
        links.append({"url": full_url, "type": item_type, "title": text, "published": ""})
    return links


def _parse_ofac_items(html: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    patterns = [
        re.compile(
            r'<div class="margin-bottom-4 search-result views-row">'
            r'.*?<a href="([^"]*)"[^>]*>(.*?)</a>'
            r".*?(\w+ \d{1,2}, \d{4})\s*-"
            r'\s*<a href="([^"]*)">(.*?)</a>'
            r".*?</div>\s*</div>\s*</div>",
            re.DOTALL,
        ),
        re.compile(
            r'<div class="font-sans-lg[^"]*"><a href="([^"]*)"[^>]*>(.*?)</a></div>'
            r".*?(\w+ \d{1,2}, \d{4})\s*-"
            r'\s*<a href="([^"]*)">(.*?)</a>',
            re.DOTALL,
        ),
    ]
    for pattern in patterns:
        for match in pattern.finditer(html):
            path = match.group(1)
            title = _html_to_plain(match.group(2))
            date_str = match.group(3).strip()
            category_url = match.group(4)
            category = _html_to_plain(match.group(5))
            url = "https://ofac.treasury.gov" + path if path.startswith("/") else path
            items.append(
                {
                    "title": title,
                    "path": path,
                    "url": url,
                    "date": date_str,
                    "category": category,
                    "category_url": category_url,
                }
            )
        if items:
            break
    return items


def _parse_ofac_detail(html: str) -> str:
    content_start = html.find('<div class="field--name-body">')
    if content_start < 0:
        content_start = html.find('class="page-content"')
    if content_start < 0:
        content_start = html.find("<main")
    content_html = ""
    if content_start >= 0:
        content_end = html.find("</main>", content_start)
        content_html = html[content_start : content_end if content_end > 0 else content_start + 50000]
    return html_to_markdown(content_html)


def _parse_eu_trade_items(
    html: str,
    filter_country: str | None,
    base_url: str,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    article_pattern = re.compile(r'<article\s+class="ecl-content-item"[^>]*>(.*?)</article>', re.DOTALL)
    for match in article_pattern.finditer(html):
        block = match.group(1)
        type_match = re.search(r'<li class="ecl-content-block__primary-meta-item">([^<]+)</li>', block)
        news_type = type_match.group(1).strip() if type_match else ""
        date_match = re.search(r"<time[^>]*>([^<]+)</time>", block)
        date_str = date_match.group(1).strip() if date_match else ""
        title_match = re.search(r'<a\s+href="([^"]*)"[^>]*data-ecl-title-link[^>]*>(.*?)</a>', block, re.DOTALL)
        if not title_match:
            title_match = re.search(r'class="ecl-link[^"]*"[^>]*href="([^"]*)"[^>]*>(.*?)</a>', block, re.DOTALL)
        if not title_match:
            continue
        path = title_match.group(1)
        title = _html_to_plain(title_match.group(2))
        full_url = urljoin(base_url, path)
        summary_match = re.search(r'<div class="ecl-content-block__description"><p>(.*?)</p>', block, re.DOTALL)
        summary = _html_to_plain(summary_match.group(1)) if summary_match else ""
        block_start = max(0, match.start() - 500)
        context_before = html[block_start : match.start()]
        country_match = re.search(r'<a href="/news_en"[^>]*>\s*([^<]+?)\s*</a>', context_before)
        country = country_match.group(1).strip() if country_match else ""
        if filter_country and not country:
            country = filter_country
        if filter_country and country and filter_country.lower() not in country.lower():
            continue
        items.append(
            {
                "title": title,
                "path": path,
                "url": full_url,
                "date": date_str,
                "news_type": news_type,
                "country_region": [country] if country else [],
                "summary": summary,
            }
        )
    return items


def _parse_eu_trade_detail(html: str) -> str:
    content_start = html.find('<div class="field--name-body">')
    if content_start < 0:
        content_start = html.find('class="content"')
    if content_start < 0:
        content_start = html.find("<main")
    content_html = ""
    if content_start >= 0:
        content_end = html.find("</main>", content_start)
        content_html = html[content_start : content_end if content_end > 0 else content_start + 50000]
    content_html = re.sub(r"<nav[^>]*>.*?</nav>", "", content_html, flags=re.DOTALL)
    content_html = re.sub(r"<header[^>]*>.*?</header>", "", content_html, flags=re.DOTALL)
    content_html = re.sub(r"<footer[^>]*>.*?</footer>", "", content_html, flags=re.DOTALL)
    return html_to_markdown(content_html)


def _absolute_bis_url(value: str | None) -> str | None:
    if not value:
        return None
    if isinstance(value, dict):
        value = value.get("url")
    if not value:
        return None
    return urljoin("https://www.bis.gov", str(value))


def _is_bis_hosted_url(value: str | None) -> bool:
    if not value:
        return False
    host = urlparse(value).netloc.lower()
    return host == "bis.gov" or host.endswith(".bis.gov")


def _html_to_plain(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", text).strip()


def _session(user_agent: str) -> requests.Session:
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.5",
        }
    )
    return session


def _slug(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", value).strip("_").lower() or "source"


def _tag_value(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", value.strip()).strip("_").lower() or "unknown"


def recent_regulatory_documents(db: Session, limit: int = 10) -> list[LegalDocument]:
    return (
        db.query(LegalDocument)
        .filter(LegalDocument.collection == REGULATORY_COLLECTION)
        .order_by(desc(LegalDocument.published_date_iso), desc(LegalDocument.updated_at))
        .limit(limit)
        .all()
    )
