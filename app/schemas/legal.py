from pydantic import BaseModel


class LegalRunResult(BaseModel):
    source_id: str
    status: str
    items_seen: int
    items_added: int
    items_updated: int
    error_message: str | None = None

