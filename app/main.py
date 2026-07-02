from __future__ import annotations

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.api.routes_home import router as home_router
from app.api.routes_regulatory import router as regulatory_router
from app.api.routes_system import router as system_router
from app.core.config import PROJECT_ROOT, get_settings
from app.core.logging import configure_logging
from app.db.base import import_models
from app.db.session import SessionLocal
from app.services.regulatory_analysis import seed_default_regulatory_interests
from app.services.regulatory_monitor import run_enabled_regulatory_sources, seed_default_regulatory_sources


configure_logging()
logger = logging.getLogger(__name__)
settings = get_settings()
scheduler = BackgroundScheduler(timezone="UTC")


def create_app() -> FastAPI:
    import_models()
    app = FastAPI(title=settings.app_name)
    template_dir = PROJECT_ROOT / "app" / "web" / "templates"
    static_dir = PROJECT_ROOT / "app" / "web" / "static"
    app.state.templates = Jinja2Templates(directory=str(template_dir))
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
    app.include_router(home_router)
    app.include_router(regulatory_router)
    app.include_router(system_router)

    @app.on_event("startup")
    def on_startup() -> None:
        _ensure_data_dirs()
        _run_migrations()
        with SessionLocal() as db:
            seed_default_regulatory_sources(db)
            seed_default_regulatory_interests(db)
        if settings.scheduler_enabled and not scheduler.running:
            scheduler.add_job(_run_daily_monitors, "cron", hour=1, minute=0, id="daily_monitors")
            scheduler.start()
            logger.info("APScheduler started")

    @app.on_event("shutdown")
    def on_shutdown() -> None:
        if scheduler.running:
            scheduler.shutdown(wait=False)

    return app


def _ensure_data_dirs() -> None:
    data_dir = settings.resolved_data_dir()
    for path in [
        data_dir / "regulatory" / "raw",
        data_dir / "regulatory" / "markdown",
        data_dir / "regulatory" / "reports",
        data_dir / "logs",
        data_dir / "backups",
    ]:
        Path(path).mkdir(parents=True, exist_ok=True)


def _run_migrations() -> None:
    alembic_cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    command.upgrade(alembic_cfg, "head")


def _run_daily_monitors() -> None:
    with SessionLocal() as db:
        run_enabled_regulatory_sources(db)


app = create_app()
