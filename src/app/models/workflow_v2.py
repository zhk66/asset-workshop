from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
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


class OperatorProduct(Base, TimestampMixin):
    """Per-operator private product catalog (strictly isolated by owner_id; never shared across operators)."""

    __tablename__ = "operator_products"
    __table_args__ = (
        Index("ix_operator_products_team_owner", "team_id", "owner_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    primary_symptom: Mapped[str | None] = mapped_column(String(64), nullable=True)
    category: Mapped[str] = mapped_column(String(64), default="大健康", nullable=False)
    appearance_desc: Mapped[str | None] = mapped_column(Text, nullable=True)
    usage_desc: Mapped[str | None] = mapped_column(Text, nullable=True)
    efficacy_desc: Mapped[str | None] = mapped_column(Text, nullable=True)
    packaging_noun: Mapped[str] = mapped_column(String(32), default="药盒", nullable=False)
    unit_noun: Mapped[str] = mapped_column(String(32), default="胶囊", nullable=False)
    break_even_roi: Mapped[float] = mapped_column(Float, default=1.5, nullable=False)
    bottom_compliance_png_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    top_banner_png_keys: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    top_banner_text_presets: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    reference_image_keys: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)


class DispatchOrder(Base, TimestampMixin):
    """1:1 Feishu Operator Dispatch Table row (replaces open claim hall)."""

    __tablename__ = "dispatch_orders"
    __table_args__ = (
        Index("ix_dispatch_orders_team_date", "team_id", "demand_date"),
        Index("ix_dispatch_orders_team_operator", "team_id", "operator_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    demand_date: Mapped[date] = mapped_column(Date, default=date.today, nullable=False)
    operator_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    operator_name: Mapped[str] = mapped_column(String(64), nullable=False)
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("operator_products.id", ondelete="SET NULL"), nullable=True
    )
    project_name: Mapped[str] = mapped_column(String(128), nullable=False)
    video_link: Mapped[str] = mapped_column(String(512), nullable=False)
    video_attachment_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    image_keys: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    demand_type: Mapped[str] = mapped_column(String(64), default="按文案框架剪", nullable=False)
    primary_symptom: Mapped[str | None] = mapped_column(String(64), nullable=True)
    script_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    priority_stars: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    source_asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("assets.id", ondelete="SET NULL"), nullable=True
    )


class DispatchAssignment(Base, TimestampMixin):
    """Dynamic per-editor progress, operator acceptance, and ad audit status on a DispatchOrder."""

    __tablename__ = "dispatch_assignments"
    __table_args__ = (
        UniqueConstraint("order_id", "editor_id", name="uq_dispatch_order_editor"),
        Index("ix_dispatch_assignments_team_editor", "team_id", "editor_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    order_id: Mapped[int] = mapped_column(
        ForeignKey("dispatch_orders.id", ondelete="CASCADE"), nullable=False
    )
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    editor_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    editor_name: Mapped[str] = mapped_column(String(64), nullable=False)
    # "" (empty before submit) | "in_progress" | "completed"
    progress_status: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    output_asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("assets.id", ondelete="SET NULL"), nullable=True
    )
    output_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # "pending" | "approved" | "rework"
    review_status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # "" | "all_passed" | "half_passed" | "rejected"
    audit_status: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    audit_reject_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ComplianceTaboo(Base, TimestampMixin):
    """Team-wide shared, automatically deduplicated product compliance taboo phrases."""

    __tablename__ = "compliance_taboos"
    __table_args__ = (
        UniqueConstraint("team_id", "product_name", "taboo_phrase", name="uq_team_product_taboo"),
        Index("ix_compliance_taboos_team_product", "team_id", "product_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    product_name: Mapped[str] = mapped_column(String(128), default="通用", nullable=False)
    taboo_phrase: Mapped[str] = mapped_column(String(255), nullable=False)
    safe_replacement: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_type: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    hit_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class SharedBrollClip(Base, TimestampMixin):
    """Shared product B-roll clip library for editors (isolated by product_name, default reverse=True)."""

    __tablename__ = "shared_broll_clips"
    __table_args__ = (
        Index("ix_shared_broll_team_product", "team_id", "product_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    product_name: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    object_key: Mapped[str] = mapped_column(String(512), nullable=False)
    duration_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    default_reverse: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    has_packaging_text: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    usage_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    uploader_name: Mapped[str] = mapped_column(String(64), nullable=False)
    last_used_by: Mapped[int | None] = mapped_column(Integer, nullable=True)


class AvatarProfile(Base, TimestampMixin):
    """Shared digital human base video & cloned voice sample profiles for editors."""

    __tablename__ = "avatar_profiles"
    __table_args__ = (
        Index("ix_avatar_profiles_team_type", "team_id", "profile_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    profile_type: Mapped[str] = mapped_column(String(32), nullable=False)  # avatar_video | voice_sample
    object_key: Mapped[str] = mapped_column(String(512), nullable=False)
    duration_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    gender: Mapped[str | None] = mapped_column(String(16), nullable=True)
    style_tag: Mapped[str | None] = mapped_column(String(64), nullable=True)
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
