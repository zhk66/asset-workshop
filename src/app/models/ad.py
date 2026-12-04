from datetime import date, datetime

from sqlalchemy import Date, DateTime, Float, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class AdAccount(Base, TimestampMixin):
    """Tencent Ads (incl. WeChat Channels) advertiser accounts."""

    __tablename__ = "ad_accounts"
    __table_args__ = (
        UniqueConstraint("team_id", "platform", "external_account_id", name="uq_ad_accounts_ext"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    platform: Mapped[str] = mapped_column(String(32), default="tencent_ads", nullable=False)
    external_account_id: Mapped[str] = mapped_column(String(64), nullable=False)
    account_name: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)


class AssetAdBinding(Base, TimestampMixin):
    """Ledger: which accounts an asset was launched on, how many times, first launch & offline time."""

    __tablename__ = "asset_ad_bindings"
    __table_args__ = (
        Index("ix_asset_ad_bindings_asset", "team_id", "asset_id"),
        Index("ix_asset_ad_bindings_creative", "team_id", "creative_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"), nullable=False)
    ad_account_id: Mapped[int] = mapped_column(ForeignKey("ad_accounts.id"), nullable=False)
    creative_id: Mapped[str] = mapped_column(String(64), nullable=False)
    platform_video_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    review_status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    launch_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    first_launched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    offlined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AdDailyMetric(Base, TimestampMixin):
    """Daily spend, conversion, CTR, CVR, ROI metrics per asset & account."""

    __tablename__ = "ad_daily_metrics"
    __table_args__ = (
        UniqueConstraint("asset_id", "ad_account_id", "stat_date", name="uq_ad_daily_asset_acc_date"),
        Index("ix_ad_daily_team_date", "team_id", "stat_date"),
        Index("ix_ad_daily_asset_date", "asset_id", "stat_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"), nullable=False)
    ad_account_id: Mapped[int] = mapped_column(ForeignKey("ad_accounts.id"), nullable=False)
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    impressions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    clicks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    conversions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost: Mapped[float] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    revenue: Mapped[float] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    ctr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    cvr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    roi: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    three_sec_retention: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)


class AdRejectLog(Base, TimestampMixin):
    """Daily rejection report (creative ID, rejection reason, trigger category, count)."""

    __tablename__ = "ad_reject_logs"
    __table_args__ = (
        Index("ix_ad_reject_team_date", "team_id", "report_date"),
        Index("ix_ad_reject_creative", "team_id", "creative_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), nullable=False)
    ad_account_id: Mapped[int | None] = mapped_column(ForeignKey("ad_accounts.id"), nullable=True)
    asset_id: Mapped[int | None] = mapped_column(ForeignKey("assets.id"), nullable=True)
    creative_id: Mapped[str] = mapped_column(String(64), nullable=False)
    report_date: Mapped[date] = mapped_column(Date, nullable=False)
    reject_reason: Mapped[str] = mapped_column(Text, nullable=False)
    trigger_point: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reject_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="excel_import", nullable=False)
