import hashlib
import json
import re
import string
from typing import Any


_WHITESPACE_RE = re.compile(r"\s+")
_PUNCT_TRANSLATION = str.maketrans({ch: " " for ch in string.punctuation})


def collapse_spaces(value: str) -> str:
    return _WHITESPACE_RE.sub(" ", value).strip()


def normalize_name(name: str | None) -> str:
    if not name:
        return ""
    lowered = name.lower().translate(_PUNCT_TRANSLATION)
    return collapse_spaces(lowered)


def normalize_identifier(value: str | None) -> str:
    if not value:
        return ""
    return collapse_spaces(str(value)).upper()


def normalize_address(address: str | None) -> str:
    if not address:
        return ""
    lowered = str(address).lower().translate(_PUNCT_TRANSLATION)
    return collapse_spaces(lowered)


def stable_json_hash(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def stable_text_hash(text: str | None) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()

