from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(slots=True)
class LLMInput:
    title: str
    source: str | None
    official_url: str | None
    local_archive_path: str | None
    content: str


@dataclass(slots=True)
class LLMAnalysisResult:
    provider: str
    model: str
    raw_output: str
    parsed_json: dict[str, Any] | None
    summary_cn: str | None
    importance_level: str
    importance_score: float | None
    reason_cn: str | None
    recommended_action_cn: str | None


@dataclass(slots=True)
class BriefingInput:
    title: str
    source: str | None
    published_date: str | None
    importance_level: str
    official_url: str | None
    markdown_path: str | None
    summary_cn: str | None
    reason_cn: str | None
    recommended_action_cn: str | None


@dataclass(slots=True)
class BriefingResult:
    title: str
    content_markdown: str


class LLMProvider(Protocol):
    provider: str
    model: str

    def analyze_importance(self, item: LLMInput) -> LLMAnalysisResult:
        ...

    def generate_briefing(self, items: list[BriefingInput]) -> BriefingResult:
        ...


def parse_llm_json(raw_output: str) -> dict[str, Any] | None:
    text = raw_output.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S)
    if fenced:
        try:
            return json.loads(fenced.group(1))
        except json.JSONDecodeError:
            return None
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return None
    return None


def result_from_raw(provider: str, model: str, raw_output: str) -> LLMAnalysisResult:
    parsed = parse_llm_json(raw_output)
    return result_from_parsed(provider, model, raw_output, parsed)


def result_from_parsed(
    provider: str,
    model: str,
    raw_output: str,
    parsed: dict[str, Any] | None,
) -> LLMAnalysisResult:
    if not parsed:
        return LLMAnalysisResult(
            provider=provider,
            model=model,
            raw_output=raw_output,
            parsed_json=None,
            summary_cn=None,
            importance_level="unknown",
            importance_score=None,
            reason_cn="LLM 输出不是可解析 JSON，需要人工复核。",
            recommended_action_cn="人工复核原文和模型原始输出。",
        )
    return LLMAnalysisResult(
        provider=provider,
        model=model,
        raw_output=raw_output,
        parsed_json=parsed,
        summary_cn=parsed.get("summary_cn"),
        importance_level=parsed.get("importance_level") or "unknown",
        importance_score=_float_or_none(parsed.get("importance_score")),
        reason_cn=parsed.get("reason_cn"),
        recommended_action_cn=parsed.get("recommended_action_cn"),
    )


def _float_or_none(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None

