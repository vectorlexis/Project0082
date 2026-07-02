from pydantic import BaseModel


class LLMAnalysisOut(BaseModel):
    importance_level: str
    importance_score: float | None = None
    summary_cn: str | None = None
    reason_cn: str | None = None
    recommended_action_cn: str | None = None
    raw_output: str | None = None

