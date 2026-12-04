from sqlalchemy import ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Script(Base, TimestampMixin):
    __tablename__ = "scripts"
    __table_args__ = (
        Index("ix_scripts_team_created", "team_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    source_asset_id: Mapped[int | None] = mapped_column(ForeignKey("assets.id"), nullable=True)
    framework_id: Mapped[int | None] = mapped_column(ForeignKey("frameworks.id"), nullable=True)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    rewritten_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    risk_hits_json: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    tts_audio_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    subtitle_srt_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="draft", nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class RemixPlan(Base, TimestampMixin):
    """A-G 7-slot modular remix configuration (using asset ID references, never physical copies)."""

    __tablename__ = "remix_plans"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    framework_id: Mapped[int | None] = mapped_column(ForeignKey("frameworks.id"), nullable=True)
    # method1_fix_hook | method2_fix_tail | method3_fix_both | method4_custom_order
    strategy: Mapped[str] = mapped_column(String(32), default="method4_custom_order", nullable=False)
    # {"01": [asset_id, ...], ..., "07": [asset_id, ...]}
    slot_pools_json: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    min_hamming_distance: Mapped[int] = mapped_column(Integer, default=4, nullable=False)
    selected_bgm_ids: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    script_id: Mapped[int | None] = mapped_column(ForeignKey("scripts.id"), nullable=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class RenderBatch(Base, TimestampMixin):
    __tablename__ = "render_batches"
    __table_args__ = (
        Index("ix_render_batches_team_created", "team_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    batch_type: Mapped[str] = mapped_column(String(32), default="lipsync_multi_scene", nullable=False)
    script_id: Mapped[int | None] = mapped_column(ForeignKey("scripts.id"), nullable=True)
    remix_plan_id: Mapped[int | None] = mapped_column(ForeignKey("remix_plans.id"), nullable=True)
    total_jobs: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    succeeded_jobs: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_jobs: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="queued", nullable=False)
    postprocess_config: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class RenderJob(Base, TimestampMixin):
    __tablename__ = "render_jobs"
    __table_args__ = (
        Index("ix_render_jobs_batch_status", "batch_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    batch_id: Mapped[int] = mapped_column(ForeignKey("render_batches.id", ondelete="CASCADE"), nullable=False)
    combination_json: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    bgm_track_id: Mapped[int | None] = mapped_column(ForeignKey("bgm_tracks.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="queued", nullable=False)  # queued/running/succeeded/failed
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_asset_id: Mapped[int | None] = mapped_column(ForeignKey("assets.id"), nullable=True)
