from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


def import_models() -> None:
    from app.models import briefing, change_event, csl, legal, llm, system  # noqa: F401
