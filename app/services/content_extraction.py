from __future__ import annotations

import re
import xml.etree.ElementTree as ET


BAD_CONTENT_MARKERS = (
    "due to aggressive automated scraping",
    "federal register :: request access",
    "programmatic access to these sites is limited",
    "please visit federalregister.gov api",
    "please visit ecfr.gov api",
)

MIN_CONTENT_LENGTH = 120


def html_to_markdown(html: str, url: str | None = None) -> tuple[str, str]:
    """Return extracted text and Markdown. Optional dependencies are used when installed."""
    extracted_text = ""
    markdown = ""

    try:
        import trafilatura

        extracted_text = trafilatura.extract(html, url=url, include_comments=False) or ""
    except Exception:
        extracted_text = ""

    try:
        from markdownify import markdownify

        markdown = markdownify(html, heading_style="ATX")
    except Exception:
        markdown = ""

    if not extracted_text:
        text = re.sub(r"<(script|style).*?</\1>", " ", html, flags=re.I | re.S)
        text = re.sub(r"<[^>]+>", " ", text)
        extracted_text = re.sub(r"\s+", " ", text).strip()

    if not markdown:
        markdown = extracted_text

    return extracted_text, markdown.strip()


def xml_to_text_markdown(xml_text: str, title: str | None = None) -> tuple[str, str]:
    try:
        root = ET.fromstring(xml_text.encode("utf-8"))
        text = "\n".join(part.strip() for part in root.itertext() if part and part.strip())
    except Exception:
        text = re.sub(r"<[^>]+>", " ", xml_text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if title:
        markdown = f"# {title}\n\n{text}"
    else:
        markdown = text
    return text, markdown


def plain_text_to_markdown(text: str, title: str | None = None) -> tuple[str, str]:
    cleaned = re.sub(r"\r\n?", "\n", text or "").strip()
    if title:
        return cleaned, f"# {title}\n\n{cleaned}"
    return cleaned, cleaned


def validate_extracted_content(
    text: str | None,
    markdown: str | None,
    *,
    min_length: int = MIN_CONTENT_LENGTH,
) -> tuple[bool, str | None]:
    combined = f"{text or ''}\n{markdown or ''}".strip()
    if not combined:
        return False, "正文为空。"
    lowered = combined[:3000].lower()
    if any(marker in lowered for marker in BAD_CONTENT_MARKERS):
        return False, "抓取到访问限制页，不是官方正文。"
    if len((text or "").strip()) < min_length and len((markdown or "").strip()) < min_length:
        return False, f"正文过短，少于 {min_length} 个字符。"
    return True, None
