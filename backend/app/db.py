"""SQLite persistence: cameras, rules, alerts, settings."""
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import JSON, Column
from sqlalchemy import text
from sqlmodel import Field, Session, SQLModel, create_engine, select

from .config import settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Camera(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    kind: str = "rtsp"                 # rtsp | file
    source: str                        # RTSP/HTTP URL or path of an uploaded video
    enabled: bool = True
    loop: bool = True                  # files only: restart at the end
    # [{"name": "file_1", "anchor": "feet"|"center", "points": [[x, y], ...]}], x/y in 0..1
    zones: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow)


class Rule(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    use_case: str = "CUSTOM"           # CAI-01, VOL-01, ... or CUSTOM
    camera_id: int = Field(index=True)
    enabled: bool = True
    definition: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    source_prompt: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow)


class Alert(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    rule_id: int = Field(index=True)
    camera_id: int = Field(index=True)
    use_case: str
    title: str
    severity: str = "warning"
    status: str = "new"                # new | confirmed | rejected
    requires_review: bool = False
    created_at: datetime = Field(default_factory=utcnow, index=True)
    video_time: float = 0.0
    snapshot: Optional[str] = None     # path relative to /media
    clip: Optional[str] = None
    details: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    ai: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSON))
    reviewed_at: Optional[datetime] = None
    review_note: Optional[str] = None


class Setting(SQLModel, table=True):
    key: str = Field(primary_key=True)
    value: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))


engine = None


def init_db() -> None:
    global engine
    settings.ensure_dirs()
    engine = create_engine(
        f"sqlite:///{settings.data_dir / 'framesense.db'}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(engine)


def session() -> Session:
    return Session(engine, expire_on_commit=False)


def get_setting(key: str, default: dict | None = None) -> dict:
    with session() as s:
        row = s.get(Setting, key)
        return dict(row.value) if row else dict(default or {})


def set_setting(key: str, value: dict) -> None:
    with session() as s:
        row = s.get(Setting, key) or Setting(key=key)
        row.value = value
        s.add(row)
        s.commit()


def reset_all(keep_ai_settings: bool = True) -> dict:
    """Delete every camera, video, zone, rule, alert, snapshot and extract. Cannot be undone."""
    import shutil
    from sqlmodel import delete

    with session() as s:
        counts = {"cameras": len(s.exec(select(Camera)).all()), "rules": len(s.exec(select(Rule)).all()),
                  "alerts": len(s.exec(select(Alert)).all())}
        s.exec(delete(Alert))
        s.exec(delete(Rule))
        s.exec(delete(Camera))
        for row in s.exec(select(Setting)).all():
            if not (keep_ai_settings and row.key == "ai"):
                s.delete(row)
        s.commit()
        # ids start again from 1
        try:
            s.exec(text("DELETE FROM sqlite_sequence"))
            s.commit()
        except Exception:
            s.rollback()
    files = 0
    for folder in (settings.videos_dir, settings.media_dir, settings.refs_dir):
        for item in folder.glob("*"):
            files += 1
            shutil.rmtree(item) if item.is_dir() else item.unlink()
    with engine.connect() as c:
        c.exec_driver_sql("VACUUM")
    return {**counts, "files": files}
