from __future__ import annotations

import re
from collections import Counter
from typing import Iterable

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models.csl import CSLAddress, CSLIdentifier, CSLProgram, CSLRecord


US_SOURCE_MARKERS = (
    "treasury department",
    "bureau of industry and security",
    "state department",
    "ofac",
    "bis",
)

EU_SOURCE_MARKERS = (
    "european union",
    "european commission",
    "eur-lex",
    "eu ",
)

SOURCE_CODE_MARKERS: dict[str, tuple[str, ...]] = {
    "SDN": ("specially designated nationals",),
    "SSI": ("sectoral sanctions identifications", "ssi"),
    "EL": ("entity list",),
    "DPL": ("denied persons", "dpl"),
    "UVL": ("unverified list", "uvl"),
    "MEU": ("military end user", "meu"),
    "DTC": ("itar debarred", "dtc"),
    "ISN": ("nonproliferation sanctions", "isn"),
    "PLC": ("palestinian legislative council", "plc"),
    "CMIC": ("chinese military-industrial complex", "cmic"),
    "NS-MBS": ("menu-based sanctions", "ns-mbs"),
    "CAP": ("capta",),
}

COUNTRY_ALIASES = {
    "china": "CN",
    "china, people's republic of": "CN",
    "people's republic of china": "CN",
    "people's republic of china (prc)": "CN",
    "people’s republic of china (prc)": "CN",
    "prc": "CN",
    "region: china": "CN",
    "united states": "US",
    "united states of america": "US",
    "u.s.": "US",
    "usa": "US",
    "uk": "GB",
    "u.k.": "GB",
    "united kingdom": "GB",
    "great britain": "GB",
    "britain": "GB",
    "hong kong": "HK",
    "hong kong sar": "HK",
    "china hong kong": "HK",
    "macao": "MO",
    "macau": "MO",
    "taiwan": "TW",
    "taiwan, province of china": "TW",
    "european union": "EU",
    "eu": "EU",
    "turkiye": "TR",
    "türkiye": "TR",
    "turkey": "TR",
    "turkey (turkiye)": "TR",
    "dprk": "KP",
    "man, isle of": "IM",
    "region: russia": "RU",
    "crimea (occupied)": "克里米亚（被占领）",
    "region: commonwealth of independent states": "独联体地区",
    "region: jammu and kashmir": "查谟和克什米尔地区",
    "region: kafia kingi": "卡菲亚金吉地区",
    "region: north gaza": "加沙北部地区",
    "region: northern gaza": "加沙北部地区",
    "region: northern mali": "马里北部地区",
    "region: west bank": "约旦河西岸",
    "undetermined": "未确定",
}

SPECIAL_REGION_LABELS = {
    "EU": "欧盟",
    "HK": "中国香港",
    "MO": "中国澳门",
    "TW": "中国台湾",
}

VERIFICATION_STATUS_LABELS = {
    "pending": "未核对",
    "verified": "已核对",
    "rejected": "已排除",
    "needs_review": "需复核",
}

RISK_LEVEL_LABELS = {
    "unknown": "未评估",
    "low": "低",
    "medium": "中",
    "high": "高",
    "critical": "严重",
}


def normalize_country_code(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    normalized = re.sub(r"\s+", " ", text).strip()
    lower = normalized.lower()
    if lower in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[lower]
    upper = normalized.upper()
    if upper == "UK":
        return "GB"
    if re.fullmatch(r"[A-Z]{2}", upper):
        return upper
    return normalized


def country_display(value: str | None) -> str | None:
    code = normalize_country_code(value)
    if not code:
        return None
    return SPECIAL_REGION_LABELS.get(code, code)


def source_code(source: str | None) -> str:
    if not source:
        return "Unknown"
    text = source.strip()
    match = re.search(r"\(([A-Za-z0-9/_ -]{2,24})\)", text)
    if match:
        code = match.group(1).replace(" List", "").strip()
        return code.upper()
    lower = text.lower()
    for code, markers in SOURCE_CODE_MARKERS.items():
        if any(marker in lower for marker in markers):
            return code
    words = [word[0] for word in re.findall(r"[A-Za-z0-9]+", text)[:4]]
    return "".join(words).upper() or "Unknown"


def source_jurisdiction(source: str | None) -> tuple[str, str]:
    if not source:
        return "Unknown", "法域未识别"
    lower = source.lower()
    if any(marker in lower for marker in US_SOURCE_MARKERS):
        return "US", "US"
    if any(marker in lower for marker in EU_SOURCE_MARKERS):
        return "EU", "欧盟"
    return "Unknown", "法域未识别"


def source_display(source: str | None) -> str:
    code = source_code(source)
    if code != "Unknown":
        return code
    return "清单来源未识别"


def subject_type_display(value: str | None) -> str:
    if not value or value == "Unknown":
        return "类型未识别"
    return value


def verification_status_label(value: str | None) -> str:
    return VERIFICATION_STATUS_LABELS.get(value or "pending", value or "未核对")


def risk_level_label(value: str | None) -> str:
    return RISK_LEVEL_LABELS.get(value or "unknown", value or "未评估")


def jurisdiction_filter_clause(value: str):
    code = (value or "").strip().upper()
    if not code:
        return None
    if code in {"US", "USA", "U.S.", "UNITED STATES", "美国"}:
        return or_(*(CSLRecord.source.ilike(f"%{marker}%") for marker in US_SOURCE_MARKERS))
    if code in {"EU", "EUROPEAN UNION", "欧盟"}:
        return or_(*(CSLRecord.source.ilike(f"%{marker}%") for marker in EU_SOURCE_MARKERS))
    return CSLRecord.source.ilike(f"%{value.strip()}%")


def source_filter_clause(value: str):
    stripped = (value or "").strip()
    code = stripped.upper()
    markers = SOURCE_CODE_MARKERS.get(code)
    if markers:
        return or_(*(CSLRecord.source.ilike(f"%{marker}%") for marker in markers))
    return CSLRecord.source.ilike(f"%{stripped}%")


def country_filter_clause(value: str):
    code = normalize_country_code(value)
    if not code:
        return None
    aliases = _country_filter_aliases(code)
    return or_(
        *(CSLRecord.country_primary.ilike(alias) for alias in aliases),
        *(CSLAddress.country.ilike(alias) for alias in aliases),
    )


def get_csl_filter_options(db: Session) -> dict[str, list[dict[str, str]]]:
    return {
        "jurisdictions": _jurisdiction_options(db),
        "sources": _source_options(db),
        "countries": _country_options(db),
        "types": _type_options(db),
        "programs": _program_options(db),
        "verification_statuses": [
            {"value": value, "label": label}
            for value, label in VERIFICATION_STATUS_LABELS.items()
        ],
    }


def _jurisdiction_options(db: Session) -> list[dict[str, str]]:
    seen: dict[str, str] = {}
    for (source,) in db.query(CSLRecord.source).distinct().all():
        code, label = source_jurisdiction(source)
        if code != "Unknown":
            seen[code] = label
    return [{"value": code, "label": label} for code, label in sorted(seen.items())]


def _source_options(db: Session) -> list[dict[str, str]]:
    counter: Counter[str] = Counter()
    examples: dict[str, str] = {}
    for source, count in db.query(CSLRecord.source, func.count(CSLRecord.id)).group_by(CSLRecord.source).all():
        code = source_code(source)
        value = code if code != "Unknown" else (source or "Unknown")
        counter[value] += count or 0
        examples.setdefault(value, source or "Unknown")
    return [
        {"value": value, "label": value, "title": examples[value], "count": str(counter[value])}
        for value in sorted(counter, key=lambda item: (-counter[item], item))
    ]


def _country_options(db: Session) -> list[dict[str, str]]:
    values: list[str | None] = []
    values.extend(item[0] for item in db.query(CSLRecord.country_primary).distinct().all())
    values.extend(item[0] for item in db.query(CSLAddress.country).distinct().all())
    values.extend(item[0] for item in db.query(CSLIdentifier.country).distinct().all())
    counter: Counter[str] = Counter()
    for code in (normalize_country_code(value) for value in values):
        if code:
            counter[code] += 1
    return [
        {"value": code, "label": country_display(code) or code}
        for code in sorted(counter, key=lambda item: (item not in SPECIAL_REGION_LABELS, item))
    ]


def _type_options(db: Session) -> list[dict[str, str]]:
    rows = db.query(CSLRecord.type, func.count(CSLRecord.id)).group_by(CSLRecord.type).all()
    return [
        {"value": value or "Unknown", "label": subject_type_display(value)}
        for value, _count in sorted(rows, key=lambda row: (row[0] == "Unknown", row[0] or ""))
    ]


def _program_options(db: Session) -> list[dict[str, str]]:
    rows = (
        db.query(CSLProgram.program_code, func.count(CSLProgram.id))
        .group_by(CSLProgram.program_code)
        .order_by(func.count(CSLProgram.id).desc())
        .all()
    )
    return [{"value": value, "label": value} for value, _count in rows if value]


def _country_filter_aliases(code: str) -> list[str]:
    aliases = {code}
    for raw, mapped in COUNTRY_ALIASES.items():
        if mapped == code:
            aliases.add(raw)
    return sorted(aliases)


def compact_unique_displays(values: Iterable[str | None], limit: int = 4) -> str:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        label = country_display(value)
        if not label or label in seen:
            continue
        seen.add(label)
        result.append(label)
    return "; ".join(result[:limit]) + (" ..." if len(result) > limit else "")
