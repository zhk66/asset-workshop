import csv
from datetime import date, datetime, timedelta, timezone
import io

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import get_current_user, require_roles
from app.models.ad import AdAccount, AdDailyMetric, AdRejectLog
from app.models.asset import Asset, AssetType
from app.models.auth import Team, User, UserRole
from app.models.workflow_v2 import DispatchAssignment, DispatchOrder, OperatorProduct, ProductMaster
from app.services.notifications import create_and_push_notification, get_team_admin_ids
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


@router.get("/alerts-summary")
async def get_operator_four_alerts(
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Phase V2-M1 Operator Dashboard 4-Alert Summary:
      1. Project ROI vs operator's private `break_even_roi`
      2. Subject / Account reject ratio > 30% (P0 alert)
      3. Hot creatives with single-day cost >= 3000 RMB (1-click Fission Dispatch)
      4. Top reject reasons
    """
    # 1. Operator's private product break-even ROI thresholds
    p_stmt = select(OperatorProduct).where(OperatorProduct.team_id == current_user.team_id)
    if current_user.role != UserRole.ADMIN.value:
        p_stmt = p_stmt.where(OperatorProduct.owner_id == current_user.id)
    products = list((await db.execute(p_stmt)).scalars().all())
    default_break_even = products[0].break_even_roi if products else 1.5

    # Load recent metrics & rejects
    m_res = await db.execute(
        select(
            AdDailyMetric.creative_id,
            func.max(AdDailyMetric.component_name).label("component_name"),
            func.max(AdDailyMetric.account_uid).label("account_uid"),
            func.max(AdDailyMetric.stat_date).label("latest_date"),
            func.sum(AdDailyMetric.cost).label("total_cost"),
            func.max(AdDailyMetric.cost).label("max_daily_cost"),
            func.sum(AdDailyMetric.revenue).label("total_revenue"),
            func.avg(AdDailyMetric.roi).label("avg_roi"),
        )
        .where(AdDailyMetric.team_id == current_user.team_id)
        .group_by(AdDailyMetric.creative_id)
    )
    metric_rows = m_res.all()

    hot_creatives: list[dict] = []
    roi_below_line: list[dict] = []
    acct_total_creatives: dict[str, int] = {}

    for r in metric_rows:
        uid = r.account_uid or "未知主体"
        acct_total_creatives[uid] = acct_total_creatives.get(uid, 0) + 1
        cost = float(r.total_cost or 0)
        rev = float(r.total_revenue or 0)
        roi = round(rev / cost, 2) if cost > 0 and rev > 0 else round(float(r.avg_roi or 0), 2)
        cname = r.component_name or r.creative_id or "未命名创意"

        matched_prod = next((p for p in products if p.name and p.name in cname), None)
        be_roi = matched_prod.break_even_roi if matched_prod else default_break_even

        if float(r.max_daily_cost or 0) >= 3000.0:
            hot_creatives.append(
                {
                    "creative_id": r.creative_id,
                    "component_name": cname,
                    "account_uid": uid,
                    "max_daily_cost": round(float(r.max_daily_cost or 0), 2),
                    "roi": roi,
                    "product_name": matched_prod.name if matched_prod else "",
                }
            )
        if cost > 0 and roi < be_roi:
            roi_below_line.append(
                {
                    "creative_id": r.creative_id,
                    "component_name": cname,
                    "product_name": matched_prod.name if matched_prod else "默认项目",
                    "roi": roi,
                    "break_even_roi": be_roi,
                    "cost": round(cost, 2),
                }
            )

    hot_creatives.sort(key=lambda x: x["max_daily_cost"], reverse=True)
    roi_below_line.sort(key=lambda x: x["cost"], reverse=True)

    # 2. Subject / account reject ratio > 30% P0 check
    rj_res = await db.execute(
        select(
            AdRejectLog.account_uid,
            func.count(AdRejectLog.id).label("rej_cnt"),
        )
        .where(AdRejectLog.team_id == current_user.team_id)
        .group_by(AdRejectLog.account_uid)
    )
    subject_alerts: list[dict] = []
    for r in rj_res.all():
        uid = r.account_uid or "未知账户"
        rej_cnt = int(r.rej_cnt or 0)
        denom = max(acct_total_creatives.get(uid, 0) + rej_cnt, 1)
        rate = round(rej_cnt / denom, 4)
        if rate > 0.30 and rej_cnt >= 2:
            subject_alerts.append(
                {
                    "account_uid": uid,
                    "reject_count": rej_cnt,
                    "reject_rate": rate,
                    "p0_alert": True,
                }
            )
    subject_alerts.sort(key=lambda x: x["reject_rate"], reverse=True)

    # 4. Top reject triggers
    tr_res = await db.execute(
        select(
            AdRejectLog.trigger_point,
            func.count(AdRejectLog.id).label("cnt"),
        )
        .where(AdRejectLog.team_id == current_user.team_id)
        .group_by(AdRejectLog.trigger_point)
        .order_by(func.count(AdRejectLog.id).desc())
        .limit(8)
    )
    top_reasons = [
        {"trigger_point": r.trigger_point or "其他拒审", "count": int(r.cnt or 0)}
        for r in tr_res.all()
    ]

    # 5. Alert #5 (Account Balance < 2-day avg spend) & #6 (Daily Order Cap Check)
    acct_rows = list(
        (
            await db.execute(
                select(AdAccount).where(AdAccount.team_id == current_user.team_id)
            )
        )
        .scalars()
        .all()
    )
    daily_acct_res = await db.execute(
        select(
            AdDailyMetric.account_uid,
            AdDailyMetric.stat_date,
            func.sum(AdDailyMetric.cost).label("day_cost"),
            func.sum(AdDailyMetric.conversions).label("day_conv"),
        )
        .where(AdDailyMetric.team_id == current_user.team_id)
        .group_by(AdDailyMetric.account_uid, AdDailyMetric.stat_date)
        .order_by(AdDailyMetric.account_uid.asc(), AdDailyMetric.stat_date.desc())
    )
    acct_day_series: dict[str, list[tuple[date, float, int]]] = {}
    for r in daily_acct_res.all():
        uid_k = r.account_uid or "未知账户"
        acct_day_series.setdefault(uid_k, []).append(
            (r.stat_date, float(r.day_cost or 0), int(r.day_conv or 0))
        )

    low_balance_accounts: list[dict] = []
    daily_cap_alerts: list[dict] = []
    for ac in acct_rows:
        series = acct_day_series.get(ac.external_account_id, [])
        recent_costs = [c for _, c, _ in series[:7] if c > 0]
        avg_daily_cost = round(sum(recent_costs) / len(recent_costs), 2) if recent_costs else 0.0
        if avg_daily_cost > 0 and ac.balance_yuan < avg_daily_cost * 2.0:
            low_balance_accounts.append(
                {
                    "account_uid": ac.external_account_id,
                    "account_name": ac.account_name,
                    "balance_yuan": round(float(ac.balance_yuan), 2),
                    "avg_daily_cost": avg_daily_cost,
                    "days_remaining": round(float(ac.balance_yuan) / avg_daily_cost, 2),
                }
            )
        if ac.daily_order_cap > 0 and series:
            latest_date, _, latest_conv = series[0]
            ratio = round(latest_conv / ac.daily_order_cap, 3)
            if ratio >= 0.85:
                daily_cap_alerts.append(
                    {
                        "account_uid": ac.external_account_id,
                        "account_name": ac.account_name,
                        "stat_date": latest_date.isoformat(),
                        "today_orders": latest_conv,
                        "daily_order_cap": ac.daily_order_cap,
                        "cap_ratio": ratio,
                        "exceeded": latest_conv >= ac.daily_order_cap,
                    }
                )

    # 7. Alert #7: Day-over-day spend fluctuation >= +-50% (P0)
    spend_fluctuation_p0: list[dict] = []
    for uid_k, series in acct_day_series.items():
        if len(series) >= 2:
            d_cur, c_cur, _ = series[0]
            d_prev, c_prev, _ = series[1]
            if c_prev > 0:
                change_ratio = round((c_cur - c_prev) / c_prev, 4)
                if abs(change_ratio) >= 0.50:
                    spend_fluctuation_p0.append(
                        {
                            "account_uid": uid_k,
                            "latest_date": d_cur.isoformat(),
                            "prev_date": d_prev.isoformat(),
                            "latest_cost": round(c_cur, 2),
                            "prev_cost": round(c_prev, 2),
                            "change_ratio": change_ratio,
                            "direction": "暴涨" if change_ratio > 0 else "暴跌",
                        }
                    )
    spend_fluctuation_p0.sort(key=lambda x: abs(x["change_ratio"]), reverse=True)

    return {
        "default_break_even_roi": default_break_even,
        "roi_below_count": len(roi_below_line),
        "roi_below_list": roi_below_line[:10],
        "p0_subject_count": len(subject_alerts),
        "p0_subject_alerts": subject_alerts[:10],
        "hot_over_3000_count": len(hot_creatives),
        "hot_creatives_over_3000": hot_creatives[:10],
        "top_reject_reasons": top_reasons,
        "low_balance_count": len(low_balance_accounts),
        "low_balance_accounts": low_balance_accounts[:10],
        "daily_cap_count": len(daily_cap_alerts),
        "daily_cap_alerts": daily_cap_alerts[:10],
        "spend_fluctuation_count": len(spend_fluctuation_p0),
        "spend_fluctuation_p0": spend_fluctuation_p0[:10],
    }


class AdAccountUpsertRequest(BaseModel):
    external_account_id: str = Field(min_length=1, max_length=64)
    account_name: str = Field(min_length=1, max_length=128)
    balance_yuan: float = Field(default=0.0, ge=0.0)
    daily_order_cap: int = Field(default=0, ge=0)


@router.get("/accounts")
async def list_ad_accounts(
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    rows = (
        await db.execute(
            select(AdAccount).where(AdAccount.team_id == current_user.team_id).order_by(AdAccount.id.desc())
        )
    ).scalars().all()
    return [
        {
            "id": a.id,
            "external_account_id": a.external_account_id,
            "account_name": a.account_name,
            "balance_yuan": a.balance_yuan,
            "daily_order_cap": a.daily_order_cap,
            "status": a.status,
        }
        for a in rows
    ]


@router.post("/accounts/upsert")
async def upsert_ad_account_health(
    payload: AdAccountUpsertRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Maintain advertiser account balance & daily order cap (drives Alerts #5 & #6 prior to live API v3)."""
    res = await db.execute(
        select(AdAccount).where(
            AdAccount.team_id == current_user.team_id,
            AdAccount.platform == "tencent_ads",
            AdAccount.external_account_id == payload.external_account_id.strip(),
        )
    )
    ac = res.scalar_one_or_none()
    if ac is None:
        ac = AdAccount(
            team_id=current_user.team_id,
            platform="tencent_ads",
            external_account_id=payload.external_account_id.strip(),
            account_name=payload.account_name.strip(),
            balance_yuan=payload.balance_yuan,
            daily_order_cap=payload.daily_order_cap,
        )
        db.add(ac)
    else:
        ac.account_name = payload.account_name.strip()
        ac.balance_yuan = payload.balance_yuan
        ac.daily_order_cap = payload.daily_order_cap
    await db.commit()
    await db.refresh(ac)
    return {
        "id": ac.id,
        "external_account_id": ac.external_account_id,
        "account_name": ac.account_name,
        "balance_yuan": ac.balance_yuan,
        "daily_order_cap": ac.daily_order_cap,
    }


async def _collect_attributed_asset_metrics(
    db: AsyncSession,
    team_id: int,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[dict]:
    """Attribute AdDailyMetric rows via Asset + DispatchAssignment + DispatchOrder to Editor & Operator."""
    filters = [AdDailyMetric.team_id == team_id, AdDailyMetric.asset_id.is_not(None)]
    if start_date:
        filters.append(AdDailyMetric.stat_date >= start_date)
    if end_date:
        filters.append(AdDailyMetric.stat_date <= end_date)

    m_res = await db.execute(
        select(
            AdDailyMetric.asset_id,
            func.sum(AdDailyMetric.cost).label("cost"),
            func.sum(AdDailyMetric.revenue).label("revenue"),
            func.sum(AdDailyMetric.conversions).label("conversions"),
            func.avg(AdDailyMetric.roi).label("avg_roi"),
            func.max(AdDailyMetric.stat_date).label("latest_date"),
        )
        .where(*filters)
        .group_by(AdDailyMetric.asset_id)
    )
    m_rows = m_res.all()
    if not m_rows:
        return []

    asset_ids = [int(r.asset_id) for r in m_rows if r.asset_id is not None]
    assets_map = {
        a.id: a
        for a in (await db.execute(select(Asset).where(Asset.id.in_(asset_ids)))).scalars().all()
    }
    assigns = list(
        (
            await db.execute(
                select(DispatchAssignment).where(
                    DispatchAssignment.team_id == team_id,
                    DispatchAssignment.output_asset_id.in_(asset_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    order_ids = list({a.order_id for a in assigns})
    orders_map = (
        {
            o.id: o
            for o in (await db.execute(select(DispatchOrder).where(DispatchOrder.id.in_(order_ids)))).scalars().all()
        }
        if order_ids
        else {}
    )
    assign_by_asset = {a.output_asset_id: a for a in assigns if a.output_asset_id}

    users_map = {
        u.id: u
        for u in (await db.execute(select(User).where(User.team_id == team_id))).scalars().all()
    }

    records: list[dict] = []
    for r in m_rows:
        aid = int(r.asset_id)
        asset = assets_map.get(aid)
        if not asset:
            continue
        assign = assign_by_asset.get(aid)
        order = orders_map.get(assign.order_id) if assign else None
        tags = asset.tags or {}
        editor_id = assign.editor_id if assign else asset.created_by
        operator_id = order.operator_id if order else tags.get("pool_operator_id")
        ed_u = users_map.get(editor_id) if editor_id else None
        op_u = users_map.get(operator_id) if operator_id else None

        cost = round(float(r.cost or 0), 2)
        rev = round(float(r.revenue or 0), 2)
        roi = round(rev / cost, 2) if cost > 0 and rev > 0 else round(float(r.avg_roi or 0), 2)
        records.append(
            {
                "asset_id": aid,
                "title": asset.title,
                "product_name": asset.product_name or (order.project_name if order else ""),
                "editor_id": editor_id,
                "editor_name": (ed_u.display_name if ed_u else None) or (assign.editor_name if assign else "未知剪辑"),
                "editor_group": ed_u.group_name if ed_u else "运营一组",
                "operator_id": operator_id,
                "operator_name": (op_u.display_name if op_u else None) or (order.operator_name if order else "未知运营"),
                "operator_group": op_u.group_name if op_u else (order.group_name if order else "运营一组"),
                "cost": cost,
                "revenue": rev,
                "roi": roi,
                "conversions": int(r.conversions or 0),
                "latest_date": r.latest_date.isoformat() if r.latest_date else None,
            }
        )
    return records


@router.get("/leaderboards")
async def get_spend_roi_leaderboards(
    start_date: date | None = None,
    end_date: date | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Role-scoped Spend & ROI Leaderboards:
    - Admin: full Operator leaderboard + Editor leaderboard (clickable drill-down).
    - Operator: own group's leaderboard.
    - Editor: strictly ONLY their own finished assets' spend & ROI (no other editors / account totals).
    """
    records = await _collect_attributed_asset_metrics(
        db=db, team_id=current_user.team_id, start_date=start_date, end_date=end_date
    )

    if current_user.role == UserRole.EDITOR.value:
        mine = [x for x in records if x["editor_id"] == current_user.id]
        mine.sort(key=lambda x: x["cost"], reverse=True)
        tot_cost = round(sum(x["cost"] for x in mine), 2)
        tot_rev = round(sum(x["revenue"] for x in mine), 2)
        tot_roi = round(tot_rev / tot_cost, 2) if tot_cost > 0 else 0.0
        return {
            "role": "editor",
            "my_summary": {
                "asset_count": len(mine),
                "total_cost": tot_cost,
                "total_revenue": tot_rev,
                "roi": tot_roi,
                "conversions": sum(x["conversions"] for x in mine),
            },
            "my_assets": mine,
            "operator_leaderboard": [],
            "editor_leaderboard": [],
        }

    scoped = (
        records
        if current_user.role == UserRole.ADMIN.value
        else [x for x in records if x["operator_group"] == current_user.group_name]
    )

    def _agg(rows: list[dict], id_key: str, name_key: str, grp_key: str) -> list[dict]:
        bucket: dict[int, dict] = {}
        for x in rows:
            uid = x.get(id_key)
            if not uid:
                continue
            item = bucket.setdefault(
                int(uid),
                {
                    "user_id": int(uid),
                    "display_name": x[name_key],
                    "group_name": x[grp_key],
                    "asset_count": 0,
                    "total_cost": 0.0,
                    "total_revenue": 0.0,
                    "conversions": 0,
                },
            )
            item["asset_count"] += 1
            item["total_cost"] = round(item["total_cost"] + x["cost"], 2)
            item["total_revenue"] = round(item["total_revenue"] + x["revenue"], 2)
            item["conversions"] += x["conversions"]
        out = []
        for it in bucket.values():
            it["roi"] = round(it["total_revenue"] / it["total_cost"], 2) if it["total_cost"] > 0 else 0.0
            out.append(it)
        out.sort(key=lambda z: z["total_cost"], reverse=True)
        return out

    return {
        "role": current_user.role,
        "group_scope": "全公司" if current_user.role == UserRole.ADMIN.value else current_user.group_name,
        "operator_leaderboard": _agg(scoped, "operator_id", "operator_name", "operator_group"),
        "editor_leaderboard": _agg(scoped, "editor_id", "editor_name", "editor_group"),
    }


@router.get("/leaderboards/detail")
async def get_leaderboard_person_detail(
    person_role: str = Query(..., pattern="^(operator|editor)$"),
    user_id: int = Query(...),
    start_date: date | None = None,
    end_date: date | None = None,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Admin (or same-group Operator) drill-down: inspect one operator's or editor's per-asset spend & ROI."""
    u_res = await db.execute(select(User).where(User.id == user_id, User.team_id == current_user.team_id))
    target_user = u_res.scalar_one_or_none()
    if target_user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="成员不存在")
    if current_user.role == UserRole.OPERATOR.value and target_user.group_name != current_user.group_name:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权查看其他小组的消耗与 ROI 明细")

    records = await _collect_attributed_asset_metrics(
        db=db, team_id=current_user.team_id, start_date=start_date, end_date=end_date
    )
    key = "operator_id" if person_role == "operator" else "editor_id"
    items = [x for x in records if x.get(key) == user_id]
    items.sort(key=lambda x: x["cost"], reverse=True)
    tot_cost = round(sum(x["cost"] for x in items), 2)
    tot_rev = round(sum(x["revenue"] for x in items), 2)
    return {
        "person_role": person_role,
        "user_id": target_user.id,
        "display_name": target_user.display_name,
        "group_name": target_user.group_name,
        "total_cost": tot_cost,
        "total_revenue": tot_rev,
        "roi": round(tot_rev / tot_cost, 2) if tot_cost > 0 else 0.0,
        "items": items,
    }


@router.get("/editor-performance")
async def get_editor_performance_report(
    period: str = Query(default="week", pattern="^(day|week|month)$"),
    group_name: str | None = Query(default=None),
    download: bool = Query(default=False),
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.OPERATOR)),
    db: AsyncSession = Depends(get_db),
):
    """
    Editor productivity & quality report (by group & individual, day/week/month, CSV exportable):
      - Single clips count (target >= 30/day)
      - Delivered outputs count & remix equivalent (1 asset = 10 remixes)
      - Rework count, rework rate & reasons
      - Audit pass rate (passed / total)
    """
    days_map = {"day": 1, "week": 7, "month": 30}
    days = days_map[period]
    since_dt = datetime.now(timezone.utc) - timedelta(days=days)

    u_stmt = select(User).where(
        User.team_id == current_user.team_id,
        User.role == UserRole.EDITOR.value,
        User.is_active.is_(True),
    )
    if current_user.role == UserRole.OPERATOR.value:
        u_stmt = u_stmt.where(User.group_name == current_user.group_name)
    elif group_name and group_name.strip():
        u_stmt = u_stmt.where(User.group_name == group_name.strip())
    editors = list((await db.execute(u_stmt.order_by(User.group_name.asc(), User.id.asc()))).scalars().all())
    editor_ids = [e.id for e in editors]

    clip_rows = (
        (
            await db.execute(
                select(Asset.created_by, func.count(Asset.id).label("cnt"))
                .where(
                    Asset.team_id == current_user.team_id,
                    Asset.asset_type == AssetType.RAW_CLIP.value,
                    Asset.created_by.in_(editor_ids),
                    Asset.created_at >= since_dt,
                )
                .group_by(Asset.created_by)
            )
        ).all()
        if editor_ids
        else []
    )
    clip_cnt_map = {int(r.created_by): int(r.cnt or 0) for r in clip_rows if r.created_by}

    assigns = (
        list(
            (
                await db.execute(
                    select(DispatchAssignment).where(
                        DispatchAssignment.team_id == current_user.team_id,
                        DispatchAssignment.editor_id.in_(editor_ids),
                        DispatchAssignment.updated_at >= since_dt,
                    )
                )
            )
            .scalars()
            .all()
        )
        if editor_ids
        else []
    )
    assign_by_ed: dict[int, list[DispatchAssignment]] = {eid: [] for eid in editor_ids}
    for a in assigns:
        assign_by_ed.setdefault(a.editor_id, []).append(a)

    items: list[dict] = []
    for ed in editors:
        ed_assigns = assign_by_ed.get(ed.id, [])
        single_clips = clip_cnt_map.get(ed.id, 0)
        daily_avg = round(single_clips / days, 1)
        delivered = sum(1 for a in ed_assigns if a.progress_status == "completed" or a.submitted_at is not None)
        remix_equiv = delivered * 10
        rework_list = [a for a in ed_assigns if a.review_status == "rework"]
        rework_cnt = len(rework_list)
        rework_rate = round(rework_cnt / max(delivered + rework_cnt, 1), 4)
        audited = [a for a in ed_assigns if a.audit_status]
        passed_cnt = sum(1 for a in audited if a.audit_status in {"passed", "all_passed", "half_passed"})
        rejected_cnt = sum(1 for a in audited if a.audit_status == "rejected")
        pass_rate = round(passed_cnt / len(audited), 4) if audited else 0.0
        items.append(
            {
                "editor_id": ed.id,
                "editor_name": ed.display_name,
                "group_name": ed.group_name,
                "ai_daily_quota_limit": ed.ai_daily_quota_limit,
                "single_clips_count": single_clips,
                "daily_avg_clips": daily_avg,
                "meets_daily_30_target": daily_avg >= 30.0,
                "delivered_outputs_count": delivered,
                "remix_equivalent_count": remix_equiv,
                "rework_count": rework_cnt,
                "rework_rate": rework_rate,
                "rework_reasons": [a.review_note for a in rework_list if a.review_note][:5],
                "audit_total": len(audited),
                "audit_passed_count": passed_cnt,
                "audit_rejected_count": rejected_cnt,
                "pass_rate": pass_rate,
            }
        )

    if download:
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "所属小组",
                "剪辑姓名",
                f"周期({period})单剪短片数",
                "日均短片(达标线>=30)",
                "成片交付数",
                "折算混拼数(1=10)",
                "返工次数",
                "返工率",
                "过审数",
                "拒审数",
                "过审率",
                "返工原因汇总",
            ]
        )
        for it in items:
            writer.writerow(
                [
                    it["group_name"],
                    it["editor_name"],
                    it["single_clips_count"],
                    it["daily_avg_clips"],
                    it["delivered_outputs_count"],
                    it["remix_equivalent_count"],
                    it["rework_count"],
                    f"{it['rework_rate']*100:.1f}%",
                    it["audit_passed_count"],
                    it["audit_rejected_count"],
                    f"{it['pass_rate']*100:.1f}%",
                    " | ".join(it["rework_reasons"]),
                ]
            )
        csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
        return Response(
            content=csv_bytes,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="editor_performance_{period}.csv"'},
        )

    return {"period": period, "days": days, "items": items}
