from datetime import datetime

from sqlalchemy import JSON, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.models.base import Base, new_id, utcnow


class Tracing(Base):
    """A tracing master sheet issued from a signed handoff.

    One sheet exists per run.  The first issue wins; a retried or concurrent
    submission hands back that same sheet instead of minting a new one.
    """

    __tablename__ = "tracings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), unique=True, index=True)
    samples: Mapped[list] = mapped_column(JSON)
    rows: Mapped[list] = mapped_column(JSON)
    note: Mapped[str] = mapped_column(Text)
    tracer: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
