from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Super Compliance MVP"
    app_env: str = "local"
    database_url: str = "sqlite:///./data/app.db"
    data_dir: Path = Field(default=Path("./data"))
    scheduler_enabled: bool = False
    sentry_dsn: str = ""

    llm_provider: str = "ollama"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "gemma4:e4b"
    openai_compatible_base_url: str = ""
    openai_compatible_api_key: str = ""
    openai_compatible_model: str = ""
    llm_temperature: float = 0.2
    llm_timeout_seconds: int = 120
    llm_max_tokens: int = 1200

    federal_register_base_url: str = "https://www.federalregister.gov/api/v1"
    ecfr_base_url: str = "https://www.ecfr.gov"
    eurlex_l_series_rss_url: str = "https://eur-lex.europa.eu/EN/display-feed.rss?rssId=222"
    eu_trade_dual_use_url: str = (
        "https://policy.trade.ec.europa.eu/help-exporters-and-importers/"
        "exporting-dual-use-items_en"
    )

    def resolved_data_dir(self) -> Path:
        if self.data_dir.is_absolute():
            return self.data_dir
        return PROJECT_ROOT / self.data_dir


@lru_cache
def get_settings() -> Settings:
    return Settings()
