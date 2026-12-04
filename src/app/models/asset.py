from datetime import datetime
import enum

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class AssetType(str, enum.Enum):
    EXTERNAL_VIRAL = "external_viral"  # 外部爆款参考视频
    RAW_CLIP = "raw_clip"              # 实拍/混剪候选片段
    AVATAR_BASE = "avatar_base"        # 数字人/真人口播底板视频
    FINISHED = "finished"              # 产出成片


class Asset(Base, TimestampMixin):
    __tablename__ = "assets"
    __table_args__ = (
        Index("ix_assets_team_created", "team_id", "created_at"),
        Index("ix_assets_team_md5", "team_id", "file_md5"),
        Index("ix_assets_team_type", "team_id", "asset_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    asset_type: Mapped[str] = mapped_column(String(32), default=AssetType.RAW_CLIP.value, nullable=False)
    category: Mapped[str | None] = mapped_column(String(64), nullable=True)  # 大健康 / 快消品 等
    product_name: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)  # 同产品混剪校验
    slot_hint: Mapped[str | None] = mapped_column(String(8), nullable=True)  # 01..07 / A..G 建议槽位
    object_key: Mapped[str] = mapped_column(String(512), nullable=False)
    cover_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    file_md5: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    duration_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rights_verified: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="ready", nullable=False)
    max_concurrent_claims: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    usage_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    first_launched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    offlined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    tags: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class AssetAnalysis(Base, TimestampMixin):
    """Structured multimodal breakdown ('parse once, reuse forever')."""

    __tablename__ = "asset_analyses"
    __table_args__ = (
        UniqueConstraint("asset_id", name="uq_asset_analyses_asset_id"),
        Index("ix_asset_analyses_team_status", "team_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    asr_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    # List of storyboard segments: [{slot, title, start_sec, end_sec, strategy, execution_tips, visuals, hook_type}]
    segments_json: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    highlights_json: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    hook_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    selling_points: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    provider_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1536), nullable=True)


class Framework(Base, TimestampMixin):
    """A-G (01-07) narrative reference frameworks (8 built-in + custom)."""

    __tablename__ = "frameworks"
    __table_args__ = (
        UniqueConstraint("team_id", "category", "name", name="uq_frameworks_team_cat_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)  # 大健康 / 快消品
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # {"01": "痛点场景", "02": "放大危害", ..., "07": "引导下单"}
    slots_definition: Mapped[dict] = mapped_column(JSONB, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_builtin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class BgmTrack(Base, TimestampMixin):
    __tablename__ = "bgm_tracks"
    __table_args__ = (
        Index("ix_bgm_tracks_team_video_type", "team_id", "video_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    object_key: Mapped[str] = mapped_column(String(512), nullable=False)
    video_type: Mapped[str] = mapped_column(String(64), nullable=False)  # 口播科普 / 痛点反差 / 促单等
    mood: Mapped[str | None] = mapped_column(String(64), nullable=True)
    duration_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    rights_verified: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class BannedWord(Base, TimestampMixin):
    """Prohibited terms & Tencent Ads auto-updated rejection triggers with dynamic rejection probability."""

    __tablename__ = "banned_words"
    __table_args__ = (
        UniqueConstraint("team_id", "term", name="uq_banned_words_team_term"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    term: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(64), default="general", nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="high", nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)  # manual / tencent_reject
    suggestion: Mapped[str | None] = mapped_column(String(256), nullable=True)
    submitted_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rejected_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reject_probability: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
