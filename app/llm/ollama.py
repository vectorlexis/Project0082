from __future__ import annotations

import httpx

from app.core.config import get_settings
from app.llm.base import BriefingInput, BriefingResult, LLMAnalysisResult, LLMInput, result_from_raw
from app.llm.prompts import LEGAL_IMPORTANCE_SYSTEM_PROMPT, build_legal_importance_prompt


class OllamaProvider:
    provider = "ollama"

    def __init__(self, base_url: str | None = None, model: str | None = None):
        settings = get_settings()
        self.base_url = (base_url or settings.ollama_base_url).rstrip("/")
        self.model = model or settings.ollama_model
        self.temperature = settings.llm_temperature
        self.timeout = settings.llm_timeout_seconds

    def analyze_importance(self, item: LLMInput) -> LLMAnalysisResult:
        prompt = build_legal_importance_prompt(
            item.title, item.source, item.official_url, item.local_archive_path, item.content
        )
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": LEGAL_IMPORTANCE_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "format": "json",
            "stream": False,
            "options": {"temperature": self.temperature},
        }
        with httpx.Client(timeout=self.timeout, trust_env=False) as client:
            response = client.post(f"{self.base_url}/api/chat", json=payload)
            response.raise_for_status()
            data = response.json()
        raw = data.get("message", {}).get("content") or data.get("response") or ""
        return result_from_raw(self.provider, self.model, raw)

    def generate_briefing(self, items: list[BriefingInput]) -> BriefingResult:
        title = "LLM 生成简报"
        lines = [f"# {title}", ""]
        for item in items:
            lines.append(f"## {item.title}")
            lines.append(f"- 重要性：{item.importance_level}")
            lines.append(f"- 摘要：{item.summary_cn or '无'}")
            lines.append("")
        return BriefingResult(title=title, content_markdown="\n".join(lines))
