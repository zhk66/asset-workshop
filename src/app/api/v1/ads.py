from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import require_roles
from app.models.ad import AdDailyMetric, AdRejectLog
from app.models.auth import Team, User, UserRole
from app.services.tencent_ads import (
    build_and_archive_daily_report,
    import_tencent_metrics_csv,
    parse_tencent_reject_xlsx,
    poll_tencent_v3_review_results,
    sync_rejection_records_and_update_probs,
    verify_tencent_webhook_signature,
)

router = APIRouter(prefix="/ads", tags=["tencent-ads"])


@router.post("/import-rejects")
async def import_rejects_xlsx(
    file: UploadFile = File(...),
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Import Tencent Ads governance rejection XLSX keeping ONLY UID/AID/DCID/ComponentID, reason & review time."""
    raw = await file.read()
    try:
        records = parse_tencent_reject_xlsx(raw)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"解析拒审 XLSX 失败：{exc}",
        ) from exc

    if not records:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="未解析到有效拒审记录，请确认表格包含 UID/DCID/拒绝原因列")

    summary = await sync_rejection_records_and_update_probs(
        db=db,
        team_id=current_user.team_id,
        records=records,
        source="xlsx_import",
    )
    return summary


@router.post("/import-metrics")
async def import_metrics_csv(
    file: UploadFile = File(...),
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Import Tencent Ads creative-component CSV keeping ONLY core metrics (cost, ROI, conversions, CTR, CVR, date)."""
    raw = await file.read()
    try:
        return await import_tencent_metrics_csv(db=db, team_id=current_user.team_id, file_bytes=raw)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/tencent/webhook")
async def tencent_ads_realtime_webhook(
    request: Request,
    signature: str = Query(default=""),
    team_code: str = Query(default="default"),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Tencent Ads Marketing API v3.0 real-time Webhook receiver.
    Verifies official `sha1(post_body + secret)` signature and pushes rejection events live into AdRejectLog.
    """
    raw_body = await request.body()
    settings = get_settings()
    if not verify_tencent_webhook_signature(raw_body, signature, settings.tencent_ads_webhook_secret):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Webhook 签名校验失败")

    payload = await request.json()
    team_res = await db.execute(select(Team).where(Team.code == team_code))
    team = team_res.scalar_one_or_none()
    if team is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="团队不存在")

    now = datetime.now(timezone.utc)
    reasons = payload.get("reject_reasons") or [payload.get("reject_message") or "审核未通过"]
    if isinstance(reasons, str):
        reasons = [reasons]

    # Parse Tencent API v3.0 `reject_info_location[].time_second` or explicit `violation_time_ranges`
    time_ranges = payload.get("violation_time_ranges")
    if not time_ranges and isinstance(payload.get("reject_info_location"), list):
        secs = [
            f"{float(loc['time_second']):.1f}s"
            for loc in payload["reject_info_location"]
            if isinstance(loc, dict) and loc.get("time_second") is not None
        ]
        time_ranges = "; ".join(secs) if secs else None
    violation_speech = payload.get("violation_speech")

    records = [
        {
            "account_uid": str(payload.get("account_id") or payload.get("uid") or ""),
            "account_name": payload.get("account_name"),
            "ad_id": str(payload.get("adgroup_id") or payload.get("aid") or "") or None,
            "creative_id": str(payload.get("dynamic_creative_id") or payload.get("dcid") or "UNKNOWN"),
            "component_id": str(payload.get("component_id") or "") or None,
            "element_type": payload.get("element_type"),
            "reviewed_at": now,
            "report_date": date.today(),
            "reject_reason": str(r),
            "violation_time_ranges": str(time_ranges) if time_ranges else None,
            "violation_speech": str(violation_speech) if violation_speech else None,
            "has_appeal": False,
        }
        for r in reasons
        if str(r).strip()
    ]
    summary = await sync_rejection_records_and_update_probs(
        db=db,
        team_id=team.id,
        records=records,
        source="tencent_webhook",
    )
    return {"status": "received", **summary}


@router.post("/tencent/poll-now")
async def trigger_tencent_poll(
    account_id: str = Query(...),
    dcids: str = Query(default=""),
    _current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
) -> dict:
    id_list = [x.strip() for x in dcids.split(",") if x.strip()]
    return await poll_tencent_v3_review_results(account_id=account_id, dynamic_creative_ids=id_list)


@router.get("/rejections")
async def list_realtime_rejections(
    uid: str | None = None,
    dcid: str | None = None,
    keyword: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=200),
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Real-time rejection monitor: exact UID/AID/DCID/ComponentID, reason, review time + dynamic trigger probabilities."""
    filters = [AdRejectLog.team_id == current_user.team_id]
    if uid:
        filters.append(AdRejectLog.account_uid.ilike(f"%{uid.strip()}%"))
    if dcid:
        filters.append(
            AdRejectLog.creative_id.ilike(f"%{dcid.strip()}%")
            | AdRejectLog.component_id.ilike(f"%{dcid.strip()}%")
        )
    if keyword:
        filters.append(AdRejectLog.reject_reason.ilike(f"%{keyword.strip()}%"))
    if start_date:
        filters.append(AdRejectLog.report_date >= start_date)
    if end_date:
        filters.append(AdRejectLog.report_date <= end_date)

    total = int((await db.execute(select(func.count()).select_from(AdRejectLog).where(*filters))).scalar_one())

    stmt = (
        select(AdRejectLog)
        .where(*filters)
        .order_by(AdRejectLog.reviewed_at.desc().nullslast(), AdRejectLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = (await db.execute(stmt)).scalars().all()

    # Dynamic Top rejection reasons & probability distribution under current filter
    top_stmt = (
        select(
            AdRejectLog.trigger_point,
            func.sum(AdRejectLog.reject_count).label("cnt"),
        )
        .where(*filters)
        .group_by(AdRejectLog.trigger_point)
        .order_by(func.sum(AdRejectLog.reject_count).desc())
        .limit(12)
    )
    top_rows = (await db.execute(top_stmt)).all()
    total_cnt = sum(int(r.cnt or 0) for r in top_rows) or 1
    top_reasons = [
        {
            "trigger_point": r.trigger_point or "其他",
            "count": int(r.cnt or 0),
            "probability": round(int(r.cnt or 0) / total_cnt, 4),
        }
        for r in top_rows
    ]

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "top_reasons": top_reasons,
        "items": [
            {
                "id": r.id,
                "account_uid": r.account_uid,
                "account_name": r.account_name,
                "ad_id": r.ad_id,
                "creative_id": r.creative_id,
                "component_id": r.component_id,
                "element_type": r.element_type,
                "reviewed_at": r.reviewed_at,
                "report_date": r.report_date,
                "reject_reason": r.reject_reason,
                "trigger_point": r.trigger_point,
                "violation_time_ranges": r.violation_time_ranges,
                "violation_speech": r.violation_speech,
                "has_appeal": r.has_appeal,
                "reject_count": r.reject_count,
                "source": r.source,
            }
            for r in rows
        ],
    }


@router.get("/daily-export")
async def export_daily_structured_report(
    target_date: date | None = None,
    download: bool = False,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
):
    """
    Archive all data for `target_date` (defaults to yesterday) into MinIO/NAS under `daily_archive/{date}/`
    and export structured CSV report with actionable rejection & spend optimization advice.
    """
    result = await build_and_archive_daily_report(
        db=db,
        team_id=current_user.team_id,
        target_date=target_date,
    )
    if download:
        filename = f"daily_report_{result['date']}.csv"
        return Response(
            content=result["csv_bytes"],
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    return {k: v for k, v in result.items() if k != "csv_bytes"}


@router.get("/metrics/summary")
async def list_core_metrics_summary(
    start_date: date | None = None,
    end_date: date | None = None,
    min_cost: float = Query(default=0.0, ge=0.0),
    min_roi: float | None = None,
    keyword: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=100),
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Streamlined asset/creative ledger:
    First launch date, account count, total spend, total conversions, ROI, avg CTR/CVR.
    """
    filters = [AdDailyMetric.team_id == current_user.team_id]
    if start_date:
        filters.append(AdDailyMetric.stat_date >= start_date)
    if end_date:
        filters.append(AdDailyMetric.stat_date <= end_date)
    if keyword:
        kw = f"%{keyword.strip()}%"
        filters.append(
            AdDailyMetric.component_name.ilike(kw)
            | AdDailyMetric.creative_id.ilike(kw)
            | AdDailyMetric.component_id.ilike(kw)
            | AdDailyMetric.account_uid.ilike(kw)
        )

    grouped = (
        select(
            AdDailyMetric.component_id,
            AdDailyMetric.creative_id,
            func.max(AdDailyMetric.component_name).label("component_name"),
            func.min(AdDailyMetric.stat_date).label("first_launch_date"),
            func.max(AdDailyMetric.stat_date).label("last_active_date"),
            func.count(func.distinct(AdDailyMetric.account_uid)).label("account_count"),
            func.sum(AdDailyMetric.cost).label("total_cost"),
            func.sum(AdDailyMetric.revenue).label("total_revenue"),
            func.sum(AdDailyMetric.conversions).label("total_conversions"),
            func.sum(AdDailyMetric.impressions).label("total_impressions"),
            func.avg(AdDailyMetric.ctr).label("avg_ctr"),
            func.avg(AdDailyMetric.cvr).label("avg_cvr"),
            func.avg(AdDailyMetric.roi).label("avg_roi"),
        )
        .where(*filters)
        .group_by(AdDailyMetric.component_id, AdDailyMetric.creative_id)
    )

    if min_cost > 0:
        grouped = grouped.having(func.sum(AdDailyMetric.cost) >= min_cost)
    if min_roi is not None:
        grouped = grouped.having(func.avg(AdDailyMetric.roi) >= min_roi)

    subq = grouped.subquery()
    total = int((await db.execute(select(func.count()).select_from(subq))).scalar_one())

    page_rows = (
        await db.execute(
            select(subq)
            .order_by(subq.c.total_cost.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [
            {
                "component_id": r.component_id,
                "creative_id": r.creative_id,
                "component_name": r.component_name,
                "first_launch_date": r.first_launch_date,
                "last_active_date": r.last_active_date,
                "account_count": int(r.account_count or 0),
                "total_cost": round(float(r.total_cost or 0), 2),
                "total_revenue": round(float(r.total_revenue or 0), 2),
                "total_conversions": int(r.total_conversions or 0),
                "total_impressions": int(r.total_impressions or 0),
                "avg_ctr": round(float(r.avg_ctr or 0), 2),
                "avg_cvr": round(float(r.avg_cvr or 0), 2),
                "roi": round(
                    float(r.total_revenue) / float(r.total_cost)
                    if float(r.total_cost or 0) > 0 and float(r.total_revenue or 0) > 0
                    else float(r.avg_roi or 0),
                    4,
                ),
            }
            for r in page_rows
        ],
    }


@router.get("/metrics/trend")
async def get_creative_daily_trend(
    creative_id: str = Query(...),
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    stmt = (
        select(
            AdDailyMetric.stat_date,
            func.sum(AdDailyMetric.cost).label("cost"),
            func.sum(AdDailyMetric.conversions).label("conversions"),
            func.avg(AdDailyMetric.roi).label("roi"),
        )
        .where(
            AdDailyMetric.team_id == current_user.team_id,
            AdDailyMetric.creative_id == creative_id,
        )
        .group_by(AdDailyMetric.stat_date)
        .order_by(AdDailyMetric.stat_date.asc())
    )
    rows = (await db.execute(stmt)).all()
    return [
        {
            "date": r.stat_date.isoformat(),
            "cost": round(float(r.cost or 0), 2),
            "conversions": int(r.conversions or 0),
            "roi": round(float(r.roi or 0), 4),
        }
        for r in rows
    ]
