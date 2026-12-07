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


class ProductMaster(Base, TimestampMixin):
    """Tier-1 Product Master created/locked by Admin (unique bottom compliance PNG + break-even ROI)."""

    __tablename__ = "product_masters"
    __table_args__ = (
        UniqueConstraint("team_id", "name", name="uq_product_master_team_name"),
        Index("ix_product_masters_team", "team_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(64), default="大健康", nullable=False)
    primary_symptom: Mapped[str | None] = mapped_column(String(64), nullable=True)
    break_even_roi: Mapped[float] = mapped_column(Float, default=1.5, nullable=False)
    bottom_compliance_png_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    pending_compliance_png_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    compliance_png_status: Mapped[str] = mapped_column(String(32), default="approved", nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class OperatorProduct(Base, TimestampMixin):
    """Tier-2 per-operator private product profile (linked optionally to ProductMaster; isolated by owner_id)."""

    __tablename__ = "operator_products"
    __table_args__ = (
        Index("ix_operator_products_team_owner", "team_id", "owner_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    master_product_id: Mapped[int | None] = mapped_column(
        ForeignKey("product_masters.id", ondelete="SET NULL"), nullable=True, index=True
    )
    group_name: Mapped[str] = mapped_column(String(64), default="运营一组", nullable=False)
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
    pending_compliance_png_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    compliance_png_status: Mapped[str] = mapped_column(String(32), default="approved", nullable=False)
    top_banner_png_keys: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    top_banner_text_presets: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    prompt_templates: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    reference_image_keys: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)


class DispatchOrder(Base, TimestampMixin):
    """1:1 Feishu Operator Dispatch Table row (strictly isolated by group_name)."""

    __tablename__ = "dispatch_orders"
    __table_args__ = (
        Index("ix_dispatch_orders_team_date", "team_id", "demand_date"),
        Index("ix_dispatch_orders_team_operator", "team_id", "operator_id"),
        Index("ix_dispatch_orders_team_group", "team_id", "group_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    group_name: Mapped[str] = mapped_column(String(64), default="运营一组", nullable=False)
    demand_date: Mapped[date] = mapped_column(Date, default=date.today, nullable=False)
    operator_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    operator_name: Mapped[str] = mapped_column(String(64), nullable=False)
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("operator_products.id", ondelete="SET NULL"), nullable=True
    )
    project_name: Mapped[str] = mapped_column(String(128), nullable=False)
    material_keyword: Mapped[str | None] = mapped_column(String(64), nullable=True)
    video_link: Mapped[str] = mapped_column(String(512), default="", nullable=False)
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
    """Dynamic per-editor progress, operator acceptance/online review, and ad audit status on a DispatchOrder."""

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
    review_screenshot_keys: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    ai_review_result: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # "" | "passed" | "rejected" (also accepts legacy "all_passed" | "half_passed")
    audit_status: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    audit_reject_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    downloaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ComplianceTaboo(Base, TimestampMixin):
    """Team-wide shared, automatically deduplicated product compliance taboo phrases."""

    __tablename__ = "compliance_taboos"
    __table_args__ = (
        UniqueConstraint("team_id", "product_name", "taboo_phrase", name="uq_team_product_taboo"),
        Index("ix_compliance_taboos_team_product", "team_id", "product_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    # "company" (全公司通用红线词) | "product" (按单个产品生效)
    scope: Mapped[str] = mapped_column(String(32), default="company", nullable=False)
    product_name: Mapped[str] = mapped_column(String(128), default="通用", nullable=False)
    taboo_phrase: Mapped[str] = mapped_column(String(255), nullable=False)
    safe_replacement: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_collision_word: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    hit_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class Notification(Base, TimestampMixin):
    """In-app unread badge + Feishu bot webhook dual-channel notification log."""

    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_recipient_read", "team_id", "recipient_id", "is_read"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    recipient_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    related_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    related_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    feishu_sent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    feishu_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class DownloadApprovalRequest(Base, TimestampMixin):
    """Historical finished/viral asset batch download audit log + Admin approval workflow."""

    __tablename__ = "download_approval_requests"
    __table_args__ = (
        Index("ix_download_approvals_team_status", "team_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    requester_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    requester_name: Mapped[str] = mapped_column(String(64), nullable=False)
    asset_ids: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    download_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class SharedBrollClip(Base, TimestampMixin):
    """Dual B-roll library: 'product_public' (team-shared, admin-only delete) & per-editor strictly isolated private B-roll ('pain_private' / 'editor_private')."""

    __tablename__ = "shared_broll_clips"
    __table_args__ = (
        Index("ix_shared_broll_team_product", "team_id", "product_name"),
        Index("ix_shared_broll_team_lib_owner", "team_id", "library_type", "owner_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    # "product_public" | "pain_private" | "editor_private"
    library_type: Mapped[str] = mapped_column(String(32), default="product_public", nullable=False)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    product_name: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    object_key: Mapped[str] = mapped_column(String(512), nullable=False)
    duration_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    default_reverse: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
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
