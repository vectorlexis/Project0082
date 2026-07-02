from __future__ import annotations

import httpx

from app.core.config import get_settings
from app.llm.base import BriefingInput, BriefingResult, LLMAnalysisResult, LLMInput, result_from_raw
from app.llm.prompts import LEGAL_IMPORTANCE_SYSTEM_PROMPT, build_legal_importance_prompt


class OpenAICompatibleProvider:
    provider = "openai_compatible"

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
    ):
        settings = get_settings()
        self.base_url = (base_url or settings.openai_compatible_base_url).rstrip("/")
        self.api_key = api_key or settings.openai_compatible_api_key
        self.model = model or settings.openai_compatible_model
        self.temperature = settings.llm_temperature
        self.timeout = settings.llm_timeout_seconds
        self.max_tokens = settings.llm_max_tokens

    def analyze_importance(self, item: LLMInput) -> LLMAnalysisResult:
        prompt = build_legal_importance_prompt(
            item.title, item.source, item.official_url, item.local_archive_path, item.content
        )
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": LEGAL_IMPORTANCE_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "response_format": {"type": "json_object"},
        }
        with httpx.Client(timeout=self.timeout, headers=headers) as client:
            response = client.post(f"{self.base_url}/chat/completions", json=payload)
            response.raise_for_status()
            data = response.json()
        raw = data.get("choices", [{}])[0].get("message", {}).get("content") or ""
        return result_from_raw(self.provider, self.model, raw)

    def generate_briefing(self, items: list[BriefingInput]) -> BriefingResult:
        title = "LLM 生成简报"
        content = "\n\n".join(f"## {item.title}\n\n{item.summary_cn or ''}" for item in items)
        return BriefingResult(title=title, content_markdown=f"# {title}\n\n{content}")

