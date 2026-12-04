from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Task(Base, TimestampMixin):
    """Operator/admin-dispatched replication tasks (1-5 stars priority) or open-pool tasks."""

    __tablename__ = "tasks"
    __table_args__ = (
        Index("ix_tasks_team_status", "team_id", "status"),
        Index("ix_tasks_team_assignee", "team_id", "assigned_to"),
        Index("ix_tasks_team_priority", "team_id", "priority_stars", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id"), nullable=False, index=True)
    script_id: Mapped[int | None] = mapped_column(ForeignKey("scripts.id"), nullable=True)
    task_mode: Mapped[str] = mapped_column(String(16), default="open", nullable=False)  # assigned | open
    priority_stars: Mapped[int] = mapped_column(Integer, default=3, server_default="3", nullable=False)  # 1..5
    production_mode: Mapped[str] = mapped_column(String(16), default="remix", server_default="remix", nullable=False)  # remix | generate
    prompt_template_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    generated_prompts_json: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="open", nullable=False)  # open/in_progress/submitted/done/cancelled
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    assigned_to: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    output_asset_id: Mapped[int | None] = mapped_column(ForeignKey("assets.id"), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AssetClaim(Base, TimestampMixin):
    """Concurrent idempotent lock: allows at most N (default 2) active claims per source asset."""

    __tablename__ = "asset_claims"
    __table_args__ = (
        Index("ix_asset_claims_asset_status", "asset_id", "status"),
        Index("ix_asset_claims_user_asset_status", "user_id", "asset_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"), nullable=False)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)  # active | completed | released
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
